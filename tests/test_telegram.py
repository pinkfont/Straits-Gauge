import pytest

from straits_gauge.telegram import TelegramError, find_chat_id, save_env_value, send_message, split_message


class FakeResponse:
    def __init__(self, data, status=200):
        self._data, self.status_code = data, status

    def json(self):
        return self._data


class FakeSession:
    """Pretends to be the Telegram API; records what was posted."""

    def __init__(self, responses):
        self.responses = responses
        self.posts = []

    def post(self, url, json, timeout):
        method = url.rsplit("/", 1)[-1]
        self.posts.append((method, json))
        return FakeResponse(self.responses[method])


def test_send_message_posts_text():
    s = FakeSession({"sendMessage": {"ok": True, "result": {}}})
    send_message("TOKEN", "42", "hello", session=s)
    assert s.posts == [("sendMessage", {"chat_id": "42", "text": "hello", "disable_web_page_preview": True})]


def test_bad_token_gives_clear_error():
    s = FakeSession({"sendMessage": {"ok": False, "error_code": 401, "description": "Unauthorized"}})
    with pytest.raises(TelegramError, match="bot token in .env is wrong"):
        send_message("BAD", "42", "hi", session=s)


def test_long_messages_are_split_on_lines():
    text = "\n".join(f"line {i:04d} " + "x" * 90 for i in range(100))
    parts = split_message(text, limit=1000)
    assert all(len(p) <= 1000 for p in parts)
    assert "\n".join(parts) == text


def test_find_chat_id_uses_latest_message():
    s = FakeSession(
        {
            "getMe": {"ok": True, "result": {"username": "sg_bot"}},
            "getUpdates": {
                "ok": True,
                "result": [
                    {"message": {"chat": {"id": 111, "first_name": "Old"}}},
                    {"message": {"chat": {"id": 222, "first_name": "Newest"}}},
                ],
            },
        }
    )
    chat = find_chat_id("T", session=s)
    assert chat.chat_id == "222" and chat.name == "Newest"


def test_find_chat_id_none_when_no_messages():
    s = FakeSession({"getMe": {"ok": True, "result": {}}, "getUpdates": {"ok": True, "result": []}})
    assert find_chat_id("T", session=s) is None


def test_bot_username():
    from straits_gauge.telegram import bot_username

    s = FakeSession({"getMe": {"ok": True, "result": {"username": "straits_gauge_bot"}}})
    assert bot_username("T", session=s) == "straits_gauge_bot"


def test_save_env_value_keeps_other_lines(tmp_path):
    env = tmp_path / ".env"
    env.write_text("TELEGRAM_BOT_TOKEN=abc:123\nTELEGRAM_CHAT_ID=\n", encoding="utf-8")
    save_env_value(env, "TELEGRAM_CHAT_ID", "222")
    assert env.read_text(encoding="utf-8") == "TELEGRAM_BOT_TOKEN=abc:123\nTELEGRAM_CHAT_ID=222\n"


def test_save_env_value_adds_missing_line(tmp_path):
    env = tmp_path / ".env"
    env.write_text("TELEGRAM_BOT_TOKEN=abc:123", encoding="utf-8")
    save_env_value(env, "TELEGRAM_CHAT_ID", "9")
    assert env.read_text(encoding="utf-8").splitlines() == ["TELEGRAM_BOT_TOKEN=abc:123", "TELEGRAM_CHAT_ID=9"]


from straits_gauge.telegram import token_problems

GOOD = "1234567890:AAEhBP0av28aBcDeFgHiJkLmNoPqRsTuVwXyZ"


def test_good_token_has_no_problems():
    assert token_problems(GOOD) == []


@pytest.mark.parametrize(
    "token, words",
    [
        (None, "empty"),
        (f'"{GOOD}"', "quote"),
        (f"bot{GOOD}", "starts with 'bot'"),
        (f" {GOOD} ", "spaces"),
        ("paste_your_token_here", "placeholder"),
        ("AAEhBP0av28aBcDeFgHiJkLmNoPqRsTuVwXyZ", "no ':'"),
    ],
)
def test_token_problems_are_explained(token, words):
    problems = token_problems(token)
    assert problems and any(words in p for p in problems)
    assert all(GOOD not in p for p in problems)  # never echo the token back
