from evaluation.fraud_quality import run_fraud_quality_evaluation


def test_offline_fraud_quality_evaluation_passes_all_scenarios():
    report = run_fraud_quality_evaluation()

    assert report["total"] == 4
    assert report["passed"] == 4
    assert report["failed"] == 0
    assert {result["scenario_id"] for result in report["results"]} == {
        "simple-device-count",
        "intermediate-alert-transaction-correlation",
        "complex-correlated-analysis",
        "customer-scope-denial",
    }
