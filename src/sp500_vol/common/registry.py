import json
import logging
from dataclasses import dataclass
from datetime import date, datetime

import lightgbm as lgb
from google.api_core.exceptions import NotFound
from google.cloud import aiplatform, storage

from sp500_vol.common.config import get_gcp_project_id, get_gcp_region
from sp500_vol.common.schema import FEATURE_COLUMNS

logger = logging.getLogger(__name__)

MODEL_NAME = "sp500-vol"
CHAMPION = "champion"
# registry needs an image, inference runs on Cloud Run
SERVING_IMAGE = "us-docker.pkg.dev/cloudrun/container/placeholder:latest"
MODEL_FILE = "model.txt"
EVAL_MODEL_FILE = "eval_model.txt"
METADATA_FILE = "metadata.json"
EVAL_METADATA_FILE = "eval_metadata.json"


# keys of metadata.json and the version labels, read by RegisteredModel
def make_eval_metadata(
    train_end: date, test_mae: dict, stressed_mae: dict, baselines: dict
) -> dict:
    return {
        "train_end": str(train_end),
        "test_mae": test_mae,
        "stressed_mae": stressed_mae,
        **baselines,
    }


# test scores stay from the eval model (ADR 6)
def make_served_metadata(
    eval_metadata: dict, train_end: date, data_end: date, baselines: dict
) -> dict:
    metadata = eval_metadata.copy()
    metadata["eval_train_end"] = eval_metadata["train_end"]
    metadata["train_end"] = str(train_end)
    metadata["data_end"] = str(data_end)
    metadata.update(baselines)
    return metadata


def make_labels(run: str, git_commit: str, snapshot: str) -> dict[str, str]:
    return {"run": run, "git_commit": git_commit, "snapshot": snapshot}


@dataclass
class RegisteredModel:
    version: str
    labels: dict[str, str]
    created: datetime
    metadata: dict
    booster: lgb.Booster

    @property
    def train_end(self) -> date:
        return date.fromisoformat(self.metadata["train_end"])

    @property
    def drift_reference_end(self) -> date:
        # older versions: train_end is their eval model's
        if "eval_train_end" not in self.metadata:
            return self.train_end
        return date.fromisoformat(self.metadata["eval_train_end"])

    @property
    def data_end(self) -> date:
        # older versions: train_end
        if "data_end" not in self.metadata:
            return self.train_end
        return date.fromisoformat(self.metadata["data_end"])

    @property
    def test_mae(self) -> dict[str, float]:
        return self.metadata["test_mae"]

    @property
    def run(self) -> str:
        return self.labels.get("run", "")

    @property
    def snapshot(self) -> str:
        return self.labels.get("snapshot", "")

    @property
    def git_commit(self) -> str:
        return self.labels.get("git_commit", "")


class ModelRegistry:
    def __init__(self) -> None:
        project = get_gcp_project_id()
        aiplatform.init(project=project, location=get_gcp_region())
        self.client = storage.Client(project=project)
        # created by Terraform (storage.tf)
        self.bucket = self.client.bucket(f"{project}-models")

    # version is a version id or an alias
    def load(self, version: str, eval_model: bool = False) -> RegisteredModel | None:
        parent = self._get_parent()
        if parent is None:
            logger.info("no model %s", MODEL_NAME)
            return None
        try:
            registered = aiplatform.Model(f"{parent}@{version}")
            metadata = json.loads(self._download(registered, METADATA_FILE))
            model_text = self._download_model(registered, eval_model)
            booster = lgb.Booster(model_str=model_text)
        except NotFound:
            logger.info("model %s@%s or its files not found", MODEL_NAME, version)
            return None
        if booster.feature_name() != FEATURE_COLUMNS:
            logger.info("model %s has other features", registered.version_id)
            return None
        return RegisteredModel(
            registered.version_id,
            dict(registered.labels),
            registered.version_create_time,
            metadata,
            booster,
        )

    def store_candidate(self, model: lgb.LGBMRegressor, metadata: dict, run_name: str) -> str:
        model_text = model.booster_.model_to_string()
        metadata_text = json.dumps(metadata, indent=2)
        self._upload(f"{run_name}/{EVAL_MODEL_FILE}", model_text)
        self._upload(f"{run_name}/{EVAL_METADATA_FILE}", metadata_text)
        return f"gs://{self.bucket.name}/{run_name}"

    def register(
        self,
        model: lgb.LGBMRegressor,
        metadata: dict,
        run_name: str,
        description: str,
        labels: dict[str, str],
    ) -> str:
        model_text = model.booster_.model_to_string()
        metadata_text = json.dumps(metadata, indent=2)
        self._upload(f"{run_name}/{MODEL_FILE}", model_text)
        self._upload(f"{run_name}/{METADATA_FILE}", metadata_text)
        registered = aiplatform.Model.upload(
            display_name=MODEL_NAME,
            artifact_uri=f"gs://{self.bucket.name}/{run_name}",
            serving_container_image_uri=SERVING_IMAGE,
            parent_model=self._get_parent(),
            version_aliases=[CHAMPION],
            version_description=description,
            labels=labels,
        )
        return registered.version_id

    def get_used_snapshots(self) -> set[str]:
        parent = self._get_parent()
        if parent is None:
            return set()
        snapshots = set()
        for info in aiplatform.models.ModelRegistry(parent).list_versions():
            version = aiplatform.Model(f"{parent}@{info.version_id}")
            if "snapshot" in version.labels:
                snapshots.add(version.labels["snapshot"])
        return snapshots

    def _upload(self, path: str, text: str) -> None:
        self.bucket.blob(path).upload_from_string(text)

    def _get_parent(self) -> str | None:
        models = aiplatform.Model.list(filter=f'display_name="{MODEL_NAME}"')
        if not models:
            return None
        if len(models) > 1:
            raise RuntimeError(f"{len(models)} models named {MODEL_NAME}, keep one")
        return models[0].resource_name

    def _download_model(self, registered: aiplatform.Model, eval_model: bool) -> str:
        if eval_model:
            try:
                return self._download(registered, EVAL_MODEL_FILE)
            except NotFound:
                # older versions: model.txt is their eval model (ADR 6)
                logger.info("version %s has no eval model", registered.version_id)
        return self._download(registered, MODEL_FILE)

    def _download(self, registered: aiplatform.Model, file: str) -> str:
        blob = storage.Blob.from_uri(f"{registered.uri}/{file}", client=self.client)
        return blob.download_as_text()
