# The gate decides if a candidate becomes the champion, all rules from ADR 6

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd
from sklearn.metrics import mean_absolute_error

from sp500_vol.common.registry import RegisteredModel
from sp500_vol.common.schema import FEATURE_COLUMNS, LABEL_COLUMN

logger = logging.getLogger(__name__)

# glossary: stressed day
VIX_STRESSED = 20
# an old champion can't block new ones forever
MAX_CHAMPION_AGE = timedelta(days=180)
# near a tie the newer data wins
MAX_ABOVE_CHAMPION = 1.02


@dataclass
class GateDecision:
    failed: list[str]
    champion_mae: float | None


def is_stressed(df: pd.DataFrame) -> pd.Series:
    return df["vix"] > VIX_STRESSED


# MAE over all test days and over the stressed test days
def get_test_mae(test: pd.DataFrame, test_errors: pd.DataFrame) -> tuple[dict, dict]:
    test_mae = test_errors.mean().to_dict()
    stressed_errors = test_errors[is_stressed(test)]
    stressed_mae = {}
    if not stressed_errors.empty:
        stressed_mae = stressed_errors.mean().to_dict()
    return test_mae, stressed_mae


def check_gate(
    test_mae: dict,
    stressed_mae: dict,
    champion: RegisteredModel | None,
    test: pd.DataFrame,
    now: datetime,
) -> GateDecision:
    champion_mae = get_champion_mae(champion, test, now)
    failed = []
    if test_mae["model"] >= test_mae["har_rv"]:
        failed.append("test MAE not below HAR-RV")
    # empty = no stressed test day, nothing to check
    if stressed_mae and stressed_mae["model"] > stressed_mae["har_rv"]:
        failed.append("stressed MAE above HAR-RV")
    if champion_mae is not None and test_mae["model"] > champion_mae * MAX_ABOVE_CHAMPION:
        failed.append("test MAE more than 2 % above champion")
    return GateDecision(failed, champion_mae)


# the champion's eval model on the same test window
def get_champion_mae(
    champion: RegisteredModel | None, test: pd.DataFrame, now: datetime
) -> float | None:
    if champion is None:
        logger.info("no champion, only HAR-RV counts")
        return None
    age = now - champion.created
    if age > MAX_CHAMPION_AGE:
        logger.info("champion is %d days old, only HAR-RV counts", age.days)
        return None
    prediction = champion.booster.predict(test[FEATURE_COLUMNS])
    return mean_absolute_error(test[LABEL_COLUMN], prediction)
