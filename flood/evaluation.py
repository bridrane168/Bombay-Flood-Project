"""Comparisons based on held-out storms and verified observation times."""

import numpy as np
import pandas as pd
from sklearn.calibration import calibration_curve
from sklearn.metrics import (auc, average_precision_score, brier_score_loss, confusion_matrix,
                             f1_score, precision_recall_curve, precision_score, recall_score,
                             roc_auc_score)

from .common import HORIZON

STEP = pd.Timedelta(minutes=30)
WINDOW = pd.Timedelta(minutes=HORIZON)
OBSERVATION_KEY = ["event_id", "cell_id", "observed_at"]


def best_f1_threshold(target, score):
    precision, recall, thresholds = precision_recall_curve(target, score)
    precision, recall = precision[:-1], recall[:-1]
    total = precision + recall
    f1 = np.divide(2 * precision * recall, total, out=np.zeros_like(total), where=total > 0)
    return float(thresholds[np.flatnonzero(f1 == f1.max())[-1]])


def metrics(target, score, threshold):
    score = np.asarray(score)
    predicted = score >= threshold
    two_classes = target.nunique() == 2
    pr_auc = None
    if two_classes:
        precision, recall, _ = precision_recall_curve(target, score)
        pr_auc = float(auc(recall, precision))
    matrix = confusion_matrix(target, predicted, labels=[0, 1]).tolist()
    return {
        "pr_auc": pr_auc, "rows": len(target), "false_alerts": matrix[0][1],
        "accuracy": float(np.mean(np.asarray(target) == predicted)),
        "missed_flooded_samples": matrix[1][0],
        "precision": float(precision_score(target, predicted, zero_division=0)),
        "recall": float(recall_score(target, predicted, zero_division=0)),
        "f1": float(f1_score(target, predicted, zero_division=0)),
        "average_precision": float(average_precision_score(target, score)) if two_classes else None,
        "roc_auc": float(roc_auc_score(target, score)) if two_classes else None,
        "confusion_matrix": matrix, "brier": float(brier_score_loss(target, score)),
    }


def evaluate_scores(test, score, threshold):
    score = np.asarray(score)
    observed, mean = calibration_curve(test.flooded, score, n_bins=10, strategy="uniform")
    scored = test.assign(score=score, predicted=score >= threshold)
    by_event = {str(key): metrics(part.flooded, part.score, threshold)
                for key, part in scored.groupby("event_id")}
    # Resample storms intact to preserve spatial and temporal dependence within each storm.
    rng = np.random.default_rng(42)
    groups = list(scored.groupby("event_id").indices.values())
    targets = scored.flooded.to_numpy()
    resamples = []
    if len(groups) > 1:
        for _ in range(300):
            indices = np.concatenate([groups[i] for i in rng.integers(0, len(groups), len(groups))])
            if np.unique(targets[indices]).size == 2:
                resamples.append(average_precision_score(targets[indices], score[indices]))
    report = metrics(test.flooded, score, threshold)
    report.update(calibration={"observed_fraction": observed.tolist(), "mean_score": mean.tolist()},
                  event_metrics=by_event,
                  average_precision_event_bootstrap_95=(np.quantile(resamples, [.025, .975]).tolist()
                                                        if resamples else None))
    return report, scored


def persistence_scores(issues, observations):
    """Use issue-time status or the preceding 30-minute observation if already delivered."""
    scores = pd.Series(np.nan, index=issues.index)
    if "available_at" not in observations:
        return scores
    indexed = observations.set_index(OBSERVATION_KEY)
    for delay in (pd.Timedelta(0), STEP):
        keys = pd.MultiIndex.from_arrays([issues.event_id, issues.cell_id, issues.issue_utc - delay],
                                         names=OBSERVATION_KEY)
        matched = indexed.reindex(keys).set_axis(issues.index)
        known = matched.flooded.where(matched.available_at.le(issues.issue_utc))
        scores = scores.fillna(known)
    return scores


def onset_report(scored, observations):
    """Measure lead to the first observed wet sample after a consecutive verified dry sample."""
    observed = observations.set_index(OBSERVATION_KEY).flooded
    event_groups = {key: part.set_index("issue_utc").predicted
                    for key, part in scored.groupby(["event_id", "cell_id"])}
    onsets = observations[observations.flooded.eq(1)]
    leads = []
    eligible = missed = transitions = 0
    for row in onsets.itertuples(index=False):
        key = (row.event_id, row.cell_id)
        first_wet = row.observed_at
        if observed.get((*key, first_wet - STEP)) != 0:
            continue
        transitions += 1
        alerts = event_groups.get(key)
        if alerts is None:
            continue
        opportunities = [at for at in (first_wet - WINDOW, first_wet - STEP)
                         if at in alerts.index and observed.get((*key, at)) == 0]
        if not opportunities:
            continue
        eligible += 1
        issued = [at for at in opportunities if alerts.loc[at]]
        if issued:
            leads.append(int((first_wet - min(issued)).total_seconds() / 60))
        else:
            missed += 1
    return {"observed_transitions": transitions, "evaluable_transitions": eligible,
            "alerted_transitions": len(leads), "missed_transitions": missed,
            "unevaluable_transitions": transitions - eligible,
            "lead_to_first_observed_wet_minutes": sorted(leads),
            "median_lead_minutes": float(np.median(leads)) if leads else None}
