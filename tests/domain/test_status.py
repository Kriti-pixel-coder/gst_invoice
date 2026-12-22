from app.domain import status


def test_every_status_is_listed_once():
    assert len(set(status.ALL)) == len(status.ALL) == 6


def test_the_working_statuses_are_in_the_list():
    for name in (status.QUEUED, status.PROCESSING, status.NEEDS_REVIEW, status.APPROVED,
                 status.REJECTED, status.FAILED):
        assert name in status.ALL
