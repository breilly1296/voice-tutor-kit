"""What a reply cost: every model run is counted, and priced at its own model's rates; and what was spent by day and
month (no API calls).

    .venv\\Scripts\\python tests\\cost_test.py
"""

import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS

os.environ.update(TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="test-key")
os.environ.pop("TUTOR_CACHE_TTL", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tutor import config, cost  # noqa: E402


def close(a, b):
    return abs(a - b) < 1e-9


def run(kind="message", model=None, i=0, o=0, read=0, write=0, hour=None, five=None):
    e = NS(type=kind, input_tokens=i, output_tokens=o, cache_read_input_tokens=read, cache_creation_input_tokens=write)
    if model:
        e.model = model
    if hour is not None or five is not None:
        e.cache_creation = NS(ephemeral_1h_input_tokens=hour or 0, ephemeral_5m_input_tokens=five or 0)
    return e


def response(runs=None, model="claude-opus-5-5", content=(), stop="end_turn", category=None, speed=None, **top):
    usage = NS(input_tokens=top.get("i", 0), output_tokens=top.get("o", 0),
               cache_read_input_tokens=top.get("read", 0), cache_creation_input_tokens=top.get("write", 0),
               iterations=runs, speed=speed)
    return NS(model=model, usage=usage, content=list(content), stop_reason=stop,
              stop_details=NS(category=category) if stop == "refusal" else None)


def handoff(category):
    return NS(type="fallback", trigger=NS(type="refusal", category=category))


def main():
    # Prices: Claude Opus 5.5 is $4 in, $20 out; a cache read is a twentieth of the input price; a cache write
    # is 1.25x the input price kept five minutes, 2x kept an hour.
    assert close(cost.price("claude-opus-5-5", 1000, 500, 20000, 3000, cache_write_1h=3000), 0.042)
    assert close(cost.price("claude-opus-5-5", 1000, 500, 20000, 3000), 0.033)
    assert close(cost.price("claude-opus-5-5", 1000, 500, 20000, 3000, 1000), 0.036)  # a mix of both lifetimes
    assert close(cost.price("claude-opus-5-5", 1000, 500, fast=True), 0.028)          # fast mode: twice
    assert close(cost.price("claude-sonnet-5", 1000, 500, fast=True), 0.007)          # no fast mode there
    # The longer id wins: Opus 5.5 is not priced as Opus 5, nor Fable 5.2 as Fable 5. Dated ids are found too.
    assert close(cost.price("claude-opus-5", 1_000_000, 0), 5.0) and close(cost.price("claude-opus-5-5", 1_000_000, 0), 4.0)
    assert close(cost.price("claude-fable-5-2", 0, 0, 1_000_000), 0.20) and close(cost.price("claude-fable-5", 0, 0, 1_000_000), 1.0)
    assert close(cost.price("claude-haiku-4-5-20251001", 1_000_000, 1_000_000), 6.0)
    assert close(cost.price("claude-opus-5-20260101", 1_000_000, 0), 5.0)
    # The 5.6 models have their own prices (they used to be taken for the plain 5), without a fast mode; and a model
    # nobody has entered yet isn't priced as the one its name begins with.
    assert close(cost.price("claude-opus-5-6", 1_000_000, 1_000_000, 1_000_000, 1_000_000), 4 + 20 + 0.20 + 5)
    assert close(cost.price("claude-sonnet-5-6", 1_000_000, 1_000_000, 1_000_000, 1_000_000), 2 + 10 + 0.10 + 2.5)
    assert close(cost.price("claude-opus-5-6", 1000, 500, fast=True), 0.014)
    assert close(cost.price("claude-opus-5-6-20261201", 1_000_000, 0), 4.0)
    assert [cost.price(m, 10, 10) for m in ("claude-opus-5-7", "claude-sonnet-5-6-mini", "claude-opus-5-2026")] == [None] * 3
    # Claude Haiku 5.5 costs five times as much on a prompt over 100,000 tokens (cached tokens count).
    assert close(cost.price("claude-haiku-5-5", 100_000, 0), 0.01) and close(cost.price("claude-haiku-5-5", 1, 0, 100_000), 0.0050005)
    assert cost.price("some-future-model", 10, 10) is None and cost.price("", 10, 10) is None

    # An ordinary reply with no list of runs: the counts at the top are the reply. With nothing saying how
    # long a cache write is kept, the lifetime the request asked for decides its price.
    t = cost.blank()
    cost.add(t, response(i=1000, o=500, read=20000, write=3000), "1h")
    assert (t["input"], t["output"], t["cache_read"], t["cache_write"], t["cache_write_1h"]) == (1000, 500, 20000, 3000, 3000)
    assert close(t["cost"], 0.042), t
    t = cost.blank()
    cost.add(t, response(i=1000, o=500, read=20000, write=3000), "5m")
    assert t["cache_write_1h"] == 0 and close(t["cost"], 0.033), t
    # When the reply does say, that is what counts.
    t = cost.blank()
    cost.add(t, response([run(i=1000, o=500, read=20000, write=3000, hour=1000, five=2000)]), "1h")
    assert t["cache_write_1h"] == 1000 and close(t["cost"], 0.036), t

    # Compaction: the pass that summarised the old context is billed, and isn't in the counts at the top.
    t = cost.blank()
    found = cost.add(t, response([run("compaction", i=180_000, o=3500), run(i=23_000, o=1000)], i=23_000, o=1000))
    assert [r["kind"] for r in found] == ["compaction", "message"]
    assert (t["input"], t["output"]) == (203_000, 4500), t
    assert close(t["cost"], (203_000 * 4 + 4500 * 20) / 1e6), t

    # A model that declined before writing anything is free in most categories...
    t = cost.blank()
    found = cost.add(t, response([run(model="claude-opus-5-5", i=535), run("fallback_message", "claude-opus-5", i=412, o=264)],
                                 model="claude-opus-5", content=[handoff("cyber")], i=412, o=264))
    assert [r["billed"] for r in found] == [False, True]
    assert (t["input"], t["output"]) == (412, 264) and close(t["cost"], (412 * 5 + 264 * 25) / 1e6), t
    # ...billed in a few, each run at its own model's rates...
    t = cost.blank()
    cost.add(t, response([run(model="claude-opus-5-5", i=535), run("fallback_message", "claude-opus-5", i=412, o=264)],
                         model="claude-opus-5", content=[handoff("bio")], i=412, o=264))
    assert t["input"] == 947 and close(t["cost"], (535 * 4 + 412 * 5 + 264 * 25) / 1e6), t
    # ...and always billed once it had started to answer.
    t = cost.blank()
    cost.add(t, response([run(model="claude-opus-5-5", i=535, o=40), run("fallback_message", "claude-opus-5", i=412, o=264)],
                         model="claude-opus-5", content=[handoff("cyber")], i=412, o=264))
    assert (t["input"], t["output"]) == (947, 304) and close(t["cost"], (535 * 4 + 40 * 20 + 412 * 5 + 264 * 25) / 1e6), t
    # Two models decline in a row: each handoff marker gives the reason for one of them, in order.
    t = cost.blank()
    found = cost.add(t, response([run(model="claude-opus-5-5", i=500), run(model="claude-opus-5", i=450),
                                  run("fallback_message", "claude-opus-4-8", i=400, o=100)],
                                 model="claude-opus-4-8", content=[handoff("cyber"), handoff("bio")]))
    assert [r["billed"] for r in found] == [False, True, True] and t["input"] == 850, t
    # A later turn sent straight to the fallback model is priced as that model.
    t = cost.blank()
    cost.add(t, response([run("fallback_message", "claude-opus-5", i=1000, o=100)], model="claude-opus-5", i=1000, o=100))
    assert close(t["cost"], (1000 * 5 + 100 * 25) / 1e6), t
    # Every model declined: free if nothing was written and the category isn't a billed one.
    t = cost.blank()
    cost.add(t, response(i=412, stop="refusal", category="cyber"))
    assert t == cost.blank(), t
    cost.add(t, response(i=412, stop="refusal", category="reasoning_extraction"))
    assert t["input"] == 412 and close(t["cost"], 412 * 4 / 1e6), t

    # Fast mode doubles the price of the runs on models that have it.
    t = cost.blank()
    cost.add(t, response(i=1000, o=500, speed="fast"))
    assert close(t["cost"], 0.028), t
    # A model with no price listed: its tokens are counted and flagged, not guessed at.
    t = cost.blank()
    cost.add(t, response(i=1000, o=500, model="some-future-model"))
    assert t["input"] == 1000 and t["cost"] == 0.0 and t["unpriced"] == 1500, t
    assert t["unpriced_models"] == ["some-future-model"], t
    before = dict(t)  # (as the session keeps it at the start of a reply)
    cost.add(t, response(i=1, o=1, model="another-one"))
    assert t["unpriced_models"] == ["another-one", "some-future-model"]
    assert before["unpriced_models"] == ["some-future-model"], "a copy made earlier stays as it was"
    cost.add(t, response(i=100, o=10))
    assert cost.since(before, t)["cost"] == t["cost"] and cost.since(before, t)["input"] == 101
    priced = dict(t)
    cost.add(t, response(i=100, o=10))
    assert cost.since(priced, t) == {**cost.blank(), "input": 100, "output": 10, "cost": 0.0006}, cost.since(priced, t)
    # A response with no usage at all changes nothing.
    t = cost.blank()
    assert cost.add(t, NS(model="claude-opus-5-5", usage=None, content=[], stop_reason="end_turn")) == [] and t == cost.blank()

    # The request asks for the cache lifetime from the settings: an hour unless told otherwise.
    from tutor import store
    from tutor.session import TutorSession
    s = TutorSession(store.create_subject("Cost Subject")["id"])
    assert config.CACHE_TTL == "1h"
    assert s._request_params()["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    config.CACHE_TTL = "5m"
    try:
        assert s._request_params()["cache_control"] == {"type": "ephemeral"}
    finally:
        config.CACHE_TTL = "1h"
    # A session saved before costs were counted is picked back up with the new counters at zero.
    state = store.find_session_state(s.id)
    state["usage"] = {"input": 5, "output": 6, "cache_read": 7, "cache_write": 8}
    store.save_session_state(s.subject_id, s.id, state)
    old = TutorSession.restore(s.id)
    assert old.usage == {**cost.blank(), "input": 5, "output": 6, "cache_read": 7, "cache_write": 8}, old.usage

    print("ok  every run is counted, at its own model's price; a model without one is named")


def at(when):
    """The app's clock at another time."""
    from tutor import store
    store.datetime = type("Clock", (datetime,), {"now": classmethod(lambda cls, tz=None: datetime.fromisoformat(when))})


def spending():
    from tutor import store as s
    sid = s.create_subject("Bookkeeping Basics")["id"]
    path = s.DATA_DIR / "costs.jsonl"

    def used(dollars, **more):
        return {**cost.blank(), "input": 100, "output": 10, "cost": dollars, **more}

    nothing = {"month": s.study_date().isoformat()[:7], "cost": 0, "by": {"session": 0, "scan": 0, "draft": 0}}
    assert not path.exists() and cost.spent() == {"today": 0, "months": [nothing], "unpriced": [], "limit": None}, cost.spent()

    data, s.DATA_DIR = s.DATA_DIR, s.DATA_DIR / "not there yet"
    assert cost.fill() == 0 and cost.spent()["today"] == 0 and not s.DATA_DIR.exists()
    s.DATA_DIR = data

    # What was spent before there was such a file: in saved sessions and with the scans.
    for session, dollars in (("20261031-200000-0001", 1.0), ("20261130-233000-0002", 2.0), ("20261201-013000-0003", 0.25)):
        s.save_session_state(sid, session, {"usage": used(dollars)})
    s.save_session_state(sid, "20261130-080000-0004", {"messages": []})  # nothing about costs in it
    s.session_log_path(sid, "20261130-080000-0005").with_suffix(".state.json").write_text("{ damaged", encoding="utf-8")
    s.save_material_record(sid, {"id": "scan", "name": "scan.pdf", "page_count": 3, "read_by": {"model": "m", "cost": 0.4},
                                 "pages": ["a"], "added": "2026-12-02T10:00:00"})
    s.save_material_record(sid, {"id": "book", "name": "book.pdf", "page_count": 3, "pages": ["a"]})
    at("2026-12-05T20:00:00")
    cost.record("session", sid, "20261201-013000-0003", used(0.05))  # that session goes on before the old costs are in
    assert cost.fill() == 4 and cost.fill() == 0
    three = {"today": 0.05, "unpriced": [], "limit": None, "months": [
        {"month": "2026-12", "cost": 0.45, "by": {"session": 0.05, "scan": 0.4, "draft": 0}},
        # The last session of November began after midnight: it belongs to the study day before.
        {"month": "2026-11", "cost": 2.2, "by": {"session": 2.2, "scan": 0, "draft": 0}},
        {"month": "2026-10", "cost": 1.0, "by": {"session": 1.0, "scan": 0, "draft": 0}}]}
    assert cost.spent(3) == cost.spent(12) == three, cost.spent(3)
    assert cost.spent(1)["months"] == three["months"][:1]
    print("ok  the first time, what earlier sessions and scans cost is entered, once")

    # How much a month may cost before they are told: the last amount counts, whatever else is entered and added up later.
    cost.set_limit(25)
    cost.set_limit(30.5)
    assert cost.spent(3) == {**three, "limit": 30.5}, cost.spent(3)

    # A day of replies, a scan and a draft: one line each; the next day they are added up to one line for each.
    for _ in range(10):
        cost.record("session", sid, "20261205-190000-0006", used(0.03))
    cost.record("close", sid, "20261205-190000-0006", used(0.02, unpriced=700, unpriced_models=["some-future-model"]))
    cost.record("scan", sid, "scan.pdf", used(0.5))
    cost.record("draft", sid, "course map", used(0.123456))
    cost.record("session", sid, "20261205-190000-0006", cost.blank())  # nothing used: nothing entered
    with path.open("ab") as f:
        # Changed by hand, or cut short.
        f.write(b'{"day": "2026-12-05", "cost": "a lot"}\n{"limit": "a lot"}\n[1]\n{"day": "2026-12-05", "co')
    lines = len(path.read_bytes().splitlines())
    s._whole.clear()
    now = cost.spent()
    assert now["today"] == 0.99 and now["unpriced"] == ["some-future-model"], now
    assert now["months"][0] == {"month": "2026-12", "cost": 1.39, "by": {"session": 0.37, "scan": 0.9, "draft": 0.12}}, now
    at("2026-12-06T03:00:00")  # still the same study day
    cost.record("session", sid, "20261205-190000-0006", used(0.01))
    assert len(path.read_bytes().splitlines()) == lines + 1 and cost.spent()["today"] == 1.0
    at("2026-12-06T09:00:00")
    was = cost.spent()["months"]
    cost.record("session", sid, "20261206-090000-0007", used(0.0000004))
    entries = [json.loads(x) for x in path.read_text("utf-8").splitlines()]
    assert len(entries) == 13 and cost.spent()["months"] == was and cost.spent()["today"] == 0, entries
    assert cost.fill() == 0, "the mark that this has been done is kept"
    assert cost.spent()["limit"] == 30.5
    cost.set_limit(None)
    assert cost.spent()["limit"] is None
    print("ok  every reply, scan and draft is entered, and earlier days take one line each")

    # It never stands in a reply's way.
    real = s.append_lines
    s.append_lines = lambda *_: (_ for _ in ()).throw(OSError(28, "No space left on device"))
    cost.record("session", sid, "20261206-090000-0007", used(0.01))
    s.append_lines = real
    cost.record("session", sid, "20261206-090000-0007", {"cost": "a lot"})
    s.delete_subject(sid)
    assert cost.spent()["months"] == was, "what was spent on a subject was spent, also when it is gone"
    s.datetime = datetime
    print("ok  a figure that can't be kept costs nobody a reply")


if __name__ == "__main__":
    spending()
    main()
    print("Cost tests passed.")
