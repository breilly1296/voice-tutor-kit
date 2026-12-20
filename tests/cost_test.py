"""What a reply cost: every model run is counted, and priced at its own model's rates (no API calls).

    .venv\\Scripts\\python tests\\cost_test.py
"""

import os
import sys
import tempfile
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

    print("Cost tests passed.")


main()
