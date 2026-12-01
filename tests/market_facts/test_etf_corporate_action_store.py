from scripts.validation.etf_corporate_action_store import quality, validate_pages


def test_empty_or_partial_official_index_cannot_certify_no_action():
    scope = {"start": "2025-01-01", "end": "2026-11-30"}
    request = {"data": {"seDate": "2024-11-27~2026-11-30", "stock": "159509,org", "pageNum": 1}}
    hit = {"secCode": "159509", "announcementId": "id"}
    empty = {"announcements": [], "totalAnnouncement": 0, "hasMore": False}
    partial = {"announcements": [hit], "totalAnnouncement": 2, "hasMore": True}
    complete = {"announcements": [hit], "totalAnnouncement": 1, "hasMore": False}
    assert validate_pages("159509.SZ", scope, [(request, empty)]) is None
    assert validate_pages("159509.SZ", scope, [(request, partial)]) is None
    assert validate_pages("159509.SZ", scope, [(request, complete)]) == [hit]
    assert quality([], False) == "HISTORY_INCOMPLETE"
    assert quality([], True) == "CONFIRMED_NO_ACTION"
    assert quality([hit], False) == "CONFIRMED_ACTION"
