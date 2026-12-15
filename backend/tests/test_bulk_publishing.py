from datetime import UTC, date, datetime
from unittest.mock import Mock, call

import pytest
from sqlmodel import Session, SQLModel, create_engine

from app.models.content import CalendarItemStatus, ContentCalendarItem, Platform, PostType
from app.services import publishing


def _item(item_id, *, company_id=1, status=CalendarItemStatus.queued, day=None, time=None):
    return ContentCalendarItem(
        id=item_id,
        company_id=company_id,
        generated_post_id=item_id,
        platform=Platform.linkedin,
        post_type=PostType.professional,
        status=status,
        scheduled_date=day,
        scheduled_time=time,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def test_bulk_only_selects_unscheduled_queued_posts_from_requested_company(monkeypatch):
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    mock_publish = Mock(return_value="published")
    monkeypatch.setattr(publishing, "publish_item", mock_publish)

    with Session(engine) as session:
        session.add_all([
            _item(1),
            _item(2, day=date(2099, 1, 1), time="09:00"),
            _item(3, day=date(2020, 1, 1)),
            _item(4, time="15:00"),
            _item(5, company_id=2),
            _item(6, status=CalendarItemStatus.approved),
        ])
        session.commit()
        assert publishing.publish_all(session, 1, user_id=12) == ["published"]
        mock_publish.assert_called_once_with(session, 1, 1, user_id=12, unscheduled_only=True)


def test_bulk_continues_if_an_item_is_scheduled_after_selection(monkeypatch):
    session = Mock()
    session.exec.return_value.all.return_value = [1, 2]
    mock_publish = Mock(side_effect=[publishing._BulkScheduleChanged, "published"])
    monkeypatch.setattr(publishing, "publish_item", mock_publish)

    assert publishing.publish_all(session, 1, user_id=12) == ["published"]
    assert mock_publish.call_args_list == [
        call(session, 1, 1, user_id=12, unscheduled_only=True),
        call(session, 1, 2, user_id=12, unscheduled_only=True),
    ]


def test_recheck_blocks_bulk_but_preserves_explicit_publish_now(monkeypatch):
    session = Mock()
    session.exec.return_value.first.return_value = (_item(1, time="15:00"), Mock())
    check_account = Mock(side_effect=RuntimeError("account lookup reached"))
    monkeypatch.setattr(publishing, "_require_publish_account", check_account)

    with pytest.raises(publishing._BulkScheduleChanged):
        publishing.publish_item(session, 1, 1, user_id=12, unscheduled_only=True)
    check_account.assert_not_called()

    with pytest.raises(RuntimeError, match="account lookup reached"):
        publishing.publish_item(session, 1, 1, user_id=12)
