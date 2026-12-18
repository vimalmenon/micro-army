from models import StageCount, StageCountListResponse, StageCountResponse, StageCountsResponse


def test_stage_count_model_fields_and_defaults():
    stage_count = StageCount(stage="discovery", count=2)

    assert stage_count.stage == "discovery"
    assert stage_count.count == 2
    assert StageCount(stage="discovery").count == 0


def test_stage_count_response_exposes_list_and_total():
    response = StageCountResponse(
        counts=[
            StageCount(stage="discovery", count=2),
            StageCount(stage="contacted", count=3),
        ],
        total=5,
    )

    assert response.model_dump() == {
        "counts": [{"stage": "discovery", "count": 2}, {"stage": "contacted", "count": 3}],
        "total": 5,
    }
    assert StageCountResponse().model_dump() == {"counts": [], "total": 0}
    assert StageCountListResponse is StageCountResponse


def test_stage_counts_response_exposes_stages_and_total():
    response = StageCountsResponse(
        stages=[
            StageCount(stage="discovery", count=2),
            StageCount(stage="contacted", count=3),
        ],
        total=5,
    )

    assert response.model_dump() == {
        "stages": [{"stage": "discovery", "count": 2}, {"stage": "contacted", "count": 3}],
        "total": 5,
    }
    assert StageCountsResponse().model_dump() == {"stages": [], "total": 0}
