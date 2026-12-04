"""Calendar export (specs/meeting-calendar-export.md, C1-C9). Real PostgreSQL, no mocks."""

from datetime import UTC, datetime, timedelta

from researchos.calendar_export import escape_text
from tests.conftest import Account, add_member, sign_up
from tests.test_meetings import api, archive, make


def calendar(account: Account, project_id: str):
    return account.client.get(api(project_id, "/calendar.ics"))


def body(response) -> str:
    assert response.status_code == 200, response.text
    return response.content.decode("utf-8")


def unfold(raw: str) -> list[str]:
    return raw.replace("\r\n ", "").split("\r\n")


def vevents(raw: str) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in unfold(raw):
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT":
            assert current is not None
            found.append(current)
            current = None
        elif current is not None:
            key, separator, value = line.partition(":")
            assert separator, line
            current[key] = value
    return found


def ics_time(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def future(days: int = 2) -> datetime:
    return (datetime.now(UTC) + timedelta(days=days)).replace(microsecond=0)


def create_series(account: Account, project: str, until_days: int = 14) -> dict:
    first = future().date()
    response = account.client.post(api(project), json={
        "title": "每周组会",
        "starts_local": f"{first}T09:00",
        "timezone": "UTC",
        "repeat_weeks": 1,
        "repeat_until": str(first + timedelta(days=until_days)),
        "duration_minutes": 45,
    })
    assert response.status_code == 201, response.text
    return response.json()


# --- C1, C7: the empty calendar and the response contract -----------------------------------


def test_c1_an_empty_project_exports_a_valid_empty_calendar(owner: Account):
    project = owner.new_project()["id"]
    response = calendar(owner, project)
    assert response.status_code == 200
    raw = response.content.decode("utf-8")
    assert raw.startswith("BEGIN:VCALENDAR\r\n")
    assert raw.endswith("END:VCALENDAR\r\n")
    assert "BEGIN:VEVENT" not in raw
    # Every line break is CRLF; a bare LF would make the file invalid.
    assert "\n" not in raw.replace("\r\n", "")


def test_c7_the_response_says_calendar_attachment_and_no_store(owner: Account):
    project = owner.new_project()["id"]
    response = calendar(owner, project)
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/calendar; charset=utf-8"
    assert response.headers["content-disposition"] == 'attachment; filename="meetings.ics"'
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


# --- C2: one-off meetings -------------------------------------------------------------------


def test_c2_a_single_future_meeting_exports_utc_times(owner: Account):
    project = owner.new_project()["id"]
    start = future()
    item = make(owner, project, "单次组会", starts_at=start.isoformat(), location="A101")
    raw = body(calendar(owner, project))
    events = vevents(raw)
    assert len(events) == 1
    event = events[0]
    assert event["UID"] == f"{item['id']}@researchos"
    assert event["DTSTAMP"].endswith("Z")
    assert event["DTSTART"] == ics_time(start)
    assert event["DTEND"] == ics_time(start + timedelta(minutes=60))
    assert event["SUMMARY"] == "单次组会"
    assert event["LOCATION"] == "A101"

    # A stated duration replaces the 60-minute default.
    later = future(3)
    with_duration = make(
        owner, project, "有天数", starts_at=later.isoformat(), duration_minutes=90,
    )
    events = vevents(body(calendar(owner, project)))
    by_uid = {event["UID"]: event for event in events}
    assert by_uid[f"{with_duration['id']}@researchos"]["DTEND"] == ics_time(
        later + timedelta(minutes=90)
    )
    # The identifier stays the same on a second download.
    again = vevents(body(calendar(owner, project)))
    assert {event["UID"] for event in again} == set(by_uid)


# --- C3-C5: recurring occurrences, cancellation and moves -----------------------------------


def test_c3_a_series_exports_each_future_scheduled_occurrence(owner: Account):
    project = owner.new_project()["id"]
    series = create_series(owner, project)
    occurrences = series["occurrences"]
    assert len(occurrences) == 3
    events = vevents(body(calendar(owner, project)))
    by_uid = {event["UID"]: event for event in events}
    assert set(by_uid) == {f"{slot['id']}@researchos" for slot in occurrences}
    for slot in occurrences:
        starts = datetime.fromisoformat(slot["starts_at"])
        event = by_uid[f"{slot['id']}@researchos"]
        assert event["DTSTART"] == ics_time(starts)
        assert event["DTEND"] == ics_time(starts + timedelta(minutes=45))
        assert event["SUMMARY"] == "每周组会"


def test_c4_cancelled_meetings_and_series_are_left_out(owner: Account):
    project = owner.new_project()["id"]
    single = make(owner, project, "取消的单次", starts_at=future().isoformat())
    cancelled = owner.client.post(
        api(project, f"/{single['id']}/cancel"), json={"expected_version": 1},
    )
    assert cancelled.status_code == 200, cancelled.text
    series = create_series(owner, project)
    stopped = owner.client.post(
        api(project, f"/{series['id']}/cancel"), json={"expected_version": 1},
    )
    assert stopped.status_code == 200, stopped.text

    raw = body(calendar(owner, project))
    assert "BEGIN:VEVENT" not in raw
    assert "取消的单次" not in raw
    assert "每周组会" not in raw


def test_c5_a_moved_occurrence_exports_its_effective_start(owner: Account):
    project = owner.new_project()["id"]
    series = create_series(owner, project, until_days=35)
    first = series["occurrences"][0]
    local = f"{future(10).date()}T03:45"
    moved = owner.client.patch(
        api(project, f"/{series['id']}/occurrences/{first['id']}"),
        json={"expected_version": 1, "action": "move", "starts_local": local},
    )
    assert moved.status_code == 200, moved.text
    slot = next(item for item in moved.json()["occurrences"] if item["id"] == first["id"])
    assert slot["starts_at"] != slot["original_starts_at"]
    events = vevents(body(calendar(owner, project)))
    event = next(item for item in events if item["UID"] == f"{first['id']}@researchos")
    assert event["DTSTART"] == ics_time(datetime.fromisoformat(slot["starts_at"]))
    assert event["DTSTART"] != ics_time(datetime.fromisoformat(first["starts_at"]))


# --- C6: permissions --------------------------------------------------------------------------


def test_c6_viewers_read_outsiders_get_404_and_archived_projects_stay_readable(owner: Account):
    project = owner.new_project()["id"]
    item = make(owner, project, "权限组会", starts_at=future().isoformat())
    viewer = add_member(owner, "viewer")
    outsider = sign_up()

    readable = calendar(viewer, project)
    assert readable.status_code == 200
    assert f"UID:{item['id']}@researchos" in body(readable)
    assert calendar(outsider, project).status_code == 404

    archive(owner, project)
    archived = calendar(owner, project)
    assert archived.status_code == 200
    assert f"UID:{item['id']}@researchos" in body(archived)
    assert calendar(viewer, project).status_code == 200


# --- C8, C9: folding and escaping -------------------------------------------------------------


def test_c8_a_long_chinese_summary_folds_on_utf8_boundaries(owner: Account):
    project = owner.new_project()["id"]
    title = "研究组会讨论进度" * 20
    make(owner, project, title, starts_at=future().isoformat())
    raw = calendar(owner, project).content
    lines = raw.split(b"\r\n")
    assert all(len(line) <= 75 for line in lines)
    assert any(line.startswith(b" ") for line in lines)  # it really folded
    # Decoding would fail if a fold landed inside a multi-byte character.
    parsed = unfold(raw.decode("utf-8"))
    assert f"SUMMARY:{escape_text(title)}" in parsed


def test_c9_text_property_values_are_escaped(owner: Account):
    project = owner.new_project()["id"]
    title = r"Lab, weekly; A\B"
    location = r"Room 101, east; wing\3"
    make(owner, project, title, starts_at=future().isoformat(), location=location)
    event = vevents(body(calendar(owner, project)))[0]
    assert event["SUMMARY"] == r"Lab\, weekly\; A\\B"
    assert event["LOCATION"] == r"Room 101\, east\; wing\\3"
    assert escape_text("first\r\nsecond\rthird\nfourth") == r"first\nsecond\nthird\nfourth"
