"""monday.com ticket mirroring. httpx.post is faked: no network."""
import httpx
import pytest

import tickets
from config import get_settings


class FakeMonday:
    """Records GraphQL calls and answers like the monday.com API."""

    def __init__(self):
        self.calls: list[dict] = []
        self.next_item_id = 9_000_000_001
        self.fail_with: dict | Exception | None = None

    def __call__(self, url, json, headers, timeout):
        self.calls.append({"url": url, "query": json["query"], "variables": json["variables"],
                           "auth": headers.get("Authorization")})
        if isinstance(self.fail_with, Exception):
            raise self.fail_with
        if self.fail_with is not None:
            body = self.fail_with
        elif "create_item" in json["query"]:
            body = {"data": {"create_item": {"id": str(self.next_item_id)}}}
        else:
            body = {"data": {"create_update": {"id": "1"}}}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))


@pytest.fixture
def monday(monkeypatch):
    fake = FakeMonday()
    monkeypatch.setattr(tickets.httpx, "post", fake)
    monkeypatch.setattr(get_settings(), "monday_api_token", "test-token")
    monkeypatch.setattr(get_settings(), "monday_board_id", "123")
    return fake


# --------------------------------------------------------------------------- no database

def test_graphql_errors_in_200_response_raise(monday):
    monday.fail_with = {"errors": [{"message": "Board not found"}], "data": None}
    with pytest.raises(tickets.MondayError, match="Board not found"):
        tickets._gql("query { me { id } }", {})


def test_transport_error_raises_monday_error(monday):
    monday.fail_with = httpx.ConnectError("down")
    with pytest.raises(tickets.MondayError):
        tickets._gql("query { me { id } }", {})


def test_item_name_drops_prefix_and_is_capped():
    assert tickets._item_name("Question: VPN is down\nmore") == "VPN is down"
    assert len(tickets._item_name("Question: " + "x" * 500)) == 200
    assert tickets._item_name("") == "Helpdesk ticket"


def test_disabled_without_token_and_board(monkeypatch):
    monkeypatch.setattr(get_settings(), "monday_api_token", "")
    assert not tickets.monday_enabled()


# --------------------------------------------------------------------------- with database

def test_ticket_is_mirrored_and_comments_follow(clean_db, monday):
    tid = tickets.create_ticket("th1", "alice", "Question: Parking pass?\nNot covered: parking")
    t = tickets.get_ticket(tid)
    assert t["user_id"] == "alice" and t["monday_item_id"] == monday.next_item_id

    create, update = monday.calls
    assert create["auth"] == "test-token"
    assert create["variables"] == {"board": "123", "name": "Parking pass?"}
    assert update["variables"]["item"] == str(monday.next_item_id)
    assert "user: alice" in update["variables"]["body"] and f"#{tid}" in update["variables"]["body"]

    tickets.add_comment(tid, "Question: and bikes?")
    assert monday.calls[-1]["variables"] == {"item": str(monday.next_item_id), "body": "Question: and bikes?"}
    assert len(tickets.get_ticket(tid)["comments"]) == 2


def test_monday_failure_keeps_local_ticket(clean_db, monday):
    monday.fail_with = {"errors": [{"message": "rate limited"}]}
    tid = tickets.create_ticket("th2", "bob", "Question: x")
    t = tickets.get_ticket(tid)
    assert t is not None and t["user_id"] == "bob" and t["monday_item_id"] is None

    # A ticket that never reached monday.com gets local comments only.
    calls = len(monday.calls)
    tickets.add_comment(tid, "more")
    assert len(monday.calls) == calls and len(tickets.get_ticket(tid)["comments"]) == 2


def test_sync_off_makes_no_calls(clean_db, monday, monkeypatch):
    monkeypatch.setattr(get_settings(), "monday_board_id", "")
    tid = tickets.create_ticket("th3", "alice", "Question: y")
    tickets.add_comment(tid, "z")
    assert monday.calls == [] and tickets.get_ticket(tid)["monday_item_id"] is None
