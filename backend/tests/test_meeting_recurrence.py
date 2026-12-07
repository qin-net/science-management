"""Recurring meetings and date exceptions on real PostgreSQL."""

from datetime import UTC, date, datetime, timedelta

from tests.conftest import Account, add_member, sign_up
from tests.test_meetings import api, archive, make, overview


def sunday(year: int, month: int, week: int) -> date:
    start = date(year, month, 1)
    return start + timedelta(days=(6 - start.weekday()) % 7 + 7 * (week - 1))


def create_series(owner: Account, project: str, start: date, until: date, **fields) -> dict:
    result = owner.client.post(
        api(project),
        json={
            "title": "Weekly lab",
            "starts_local": f"{start}T02:30",
            "timezone": "America/New_York",
            "repeat_weeks": 1,
            "repeat_until": str(until),
            "duration_minutes": 45,
            **fields,
        },
    )
    assert result.status_code == 201, result.text
    return result.json()


def test_wall_clock_cadence_and_dst_gap_and_fold(owner: Account):
    project = owner.new_project()["id"]
    year = datetime.now(UTC).year + 1
    gap = sunday(year, 3, 2)
    series = create_series(owner, project, gap - timedelta(days=7), gap + timedelta(days=7))
    starts = [datetime.fromisoformat(slot["starts_at"]) for slot in series["occurrences"]]
    assert [(instant.date(), instant.hour) for instant in starts] == [
        (gap - timedelta(days=7), 7),
        (gap + timedelta(days=7), 6),
    ]
    for slot in series["occurrences"]:
        assert datetime.fromisoformat(slot["ends_at"]) - datetime.fromisoformat(
            slot["starts_at"],
        ) == timedelta(minutes=45)
    missing_local_time = owner.client.post(
        api(project),
        json={
            "title": "Gap",
            "starts_local": f"{gap}T02:30",
            "timezone": "America/New_York",
        },
    )
    assert missing_local_time.json()["error"]["code"] == "meeting_nonexistent_time"

    fold = sunday(year, 11, 1)
    earlier = create_series(
        owner,
        project,
        fold,
        fold + timedelta(days=14),
        starts_local=f"{fold}T01:30",
        repeat_weeks=2,
    )
    assert [datetime.fromisoformat(slot["starts_at"]).hour for slot in earlier["occurrences"]] == [
        5,
        6,
    ]


def test_occurrence_move_skip_series_edit_and_countdown(owner: Account):
    project = owner.new_project()["id"]
    tomorrow = datetime.now(UTC).date() + timedelta(days=2)
    series = create_series(owner, project, tomorrow, tomorrow + timedelta(days=28), timezone="UTC")
    first, second, third, _, _ = series["occurrences"]
    series_url = api(project, f"/{series['id']}")
    assert overview(owner)["next_meeting"]["occurrence_id"] == first["id"]

    future = f"{tomorrow + timedelta(days=9)}T03:45"
    moved = owner.client.patch(
        f"{series_url}/occurrences/{first['id']}",
        json={
            "expected_version": 1,
            "action": "move",
            "starts_local": future,
        },
    )
    assert moved.status_code == 200, moved.text
    assert overview(owner)["next_meeting"]["occurrence_id"] == second["id"]
    stale = owner.client.patch(
        f"{series_url}/occurrences/{second['id']}",
        json={
            "expected_version": 1,
            "action": "cancel",
        },
    )
    assert stale.status_code == 409
    skip = owner.client.patch(
        f"{series_url}/occurrences/{second['id']}",
        json={
            "expected_version": 2,
            "action": "cancel",
        },
    )
    assert skip.status_code == 200, skip.text
    upcoming = overview(owner)["next_meeting"]
    assert upcoming["occurrence_id"] == first["id"]
    assert datetime.fromisoformat(upcoming["starts_at"]) == datetime.fromisoformat(
        f"{future}+00:00",
    )
    assert upcoming["timezone"] == "UTC"
    assert upcoming["seconds_until"] >= 0

    extended = owner.client.patch(
        series_url,
        json={
            "expected_version": 3,
            "repeat_until": str(tomorrow + timedelta(days=35)),
        },
    )
    assert extended.status_code == 200, extended.text
    occurrences = {slot["id"]: slot for slot in extended.json()["occurrences"]}
    assert second["id"] not in occurrences
    assert third["id"] in occurrences
    assert occurrences[first["id"]]["starts_at"] != occurrences[first["id"]]["original_starts_at"]

    backup = make(owner, project, "Backup", starts_at=f"{tomorrow + timedelta(days=45)}T03:00Z")
    cancelled = owner.client.post(f"{series_url}/cancel", json={"expected_version": 4})
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["cancelled_at"] and not cancelled.json()["occurrences"]
    assert overview(owner)["next_meeting"]["id"] == backup["id"]
    archive(owner, project)
    assert overview(owner)["next_meeting"] is None


def test_weekly_series_crosses_month_end_without_drifting(owner: Account):
    project = owner.new_project()["id"]
    anchor = date(2027, 1, 31)  # a month end; the weekly cadence must carry into February
    until = anchor + timedelta(days=21)
    response = owner.client.post(
        api(project),
        json={
            "title": "Month end series",
            "starts_local": f"{anchor}T09:00",
            "timezone": "UTC",
            "repeat_weeks": 1,
            "repeat_until": str(until),
            "duration_minutes": 30,
        },
    )
    assert response.status_code == 201, response.text
    slots = [datetime.fromisoformat(item["starts_at"]) for item in response.json()["occurrences"]]
    assert [slot.date() for slot in slots] == [
        anchor,
        date(2027, 2, 7),
        date(2027, 2, 14),
        date(2027, 2, 21),
    ]
    assert {slot.hour for slot in slots} == {9}
    assert all(
        datetime.fromisoformat(item["ends_at"]) - datetime.fromisoformat(item["starts_at"])
        == timedelta(minutes=30)
        for item in response.json()["occurrences"]
    )


def test_schedule_inputs_and_occurrence_permissions(owner: Account):
    project = owner.new_project()["id"]
    other = owner.new_project("Other")["id"]
    viewer = add_member(owner, "viewer")
    outsider = sign_up()
    tomorrow = datetime.now(UTC).date() + timedelta(days=2)
    for fields, code in [
        ({"timezone": "No/Such_Zone"}, "meeting_invalid_timezone"),
        (
            {"repeat_weeks": 1, "repeat_until": str(tomorrow + timedelta(days=367))},
            "meeting_invalid_recurrence",
        ),
    ]:
        response = owner.client.post(
            api(project),
            json={
                "title": "Invalid",
                "starts_local": f"{tomorrow}T09:00",
                "timezone": "UTC",
                **fields,
            },
        )
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == code
    series = create_series(owner, project, tomorrow, tomorrow + timedelta(days=7))
    slot = series["occurrences"][0]["id"]
    patch = {"expected_version": 1, "action": "cancel"}
    suffix = f"/{series['id']}/occurrences/{slot}"
    assert viewer.client.patch(api(project, suffix), json=patch).status_code == 403
    assert outsider.client.patch(api(project, suffix), json=patch).status_code == 404
    assert owner.client.patch(api(other, suffix), json=patch).status_code == 404
