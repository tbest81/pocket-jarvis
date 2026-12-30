"""A position must be missing from 3 snapshots in a row before 'closed' is reported."""
import os
import sys
import tempfile

os.environ["JARVIS_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis.skills import bingx  # noqa: E402

POS = {"BTC-USDT|LONG": {"symbol": "BTC-USDT", "side": "LONG", "amt": 0.01, "entry": 45000.0, "mark": 46000.0,
                         "margin": 50.0, "upnl": 10.0, "liq": 30000.0, "tp": 47000.0, "sl": 44000.0}}


def run(snaps):
    sent = []
    it = iter(snaps)
    bingx._snapshot = lambda: next(it)
    bingx._income = lambda sym, start: None
    bingx._balance = lambda: {"equity": "60"}
    for _ in snaps:
        bingx._cycle(sent.append)
    return sent


_REAL = bingx._snapshot, bingx._income, bingx._balance


def setup_function():
    bingx.storage.save(bingx.STATE, {})


def teardown_function():
    bingx._snapshot, bingx._income, bingx._balance = _REAL       # never leak the fakes into other test files


def test_one_empty_glitch_is_ignored():
    assert run([dict(POS), dict(POS), {}, dict(POS), dict(POS)]) == []


def test_two_empty_glitches_are_ignored():
    assert run([dict(POS), {}, {}, dict(POS)]) == []


def test_real_close_is_reported_once_after_three_misses():
    sent = run([dict(POS), {}, {}, {}, {}, {}])
    assert len(sent) == 1 and "BTC-USDT" in sent[0] and "closed" in sent[0]


def test_a_new_position_is_announced_once():
    sent = run([{}, dict(POS), dict(POS), dict(POS)])
    assert len(sent) == 1 and sent[0].startswith(bingx.config.URGENT)
    assert "BTC-USDT long opened" in sent[0] and "entry 45000.00" in sent[0] and "stop loss 44000.00" in sent[0]


def test_a_position_open_when_jarvis_starts_is_not_announced():
    assert run([dict(POS), dict(POS)]) == []


def test_a_missing_stop_loss_is_shouted():
    pos = {"ETH-USDT|SHORT": dict(POS["BTC-USDT|LONG"], symbol="ETH-USDT", side="SHORT", sl=0.0, lev=20.0)}
    sent = run([{}, pos])
    assert "NO STOP LOSS" in sent[0] and "at 20x" in sent[0]


def test_an_open_message_that_fails_is_sent_next_time():
    sent, calls = [], []
    snaps = iter([{}, dict(POS), dict(POS)])
    bingx._snapshot = lambda: next(snaps)

    def flaky(text):
        calls.append(text)
        if len(calls) == 1:
            raise RuntimeError("whatsapp down")
        sent.append(text)
    for _ in range(3):
        bingx._cycle(flaky)
    assert len(sent) == 1 and "opened" in sent[0]


# ---------------------------------------------------------------- the result is read again (28 Dec: FRAX, -2.39 reported, -3.58 true)
FRAX = {"FRAX-USDT|SHORT": {"symbol": "FRAX-USDT", "side": "SHORT", "amt": 48.137, "entry": 0.5148, "mark": 0.5644, "margin": 0.5,
                            "upnl": -2.39, "liq": 5.1353, "tp": 0.0, "sl": 0.5814}}
TRUE = {"pnl": -3.5621, "fee": -0.0142, "fund": 0.0, "liq": False, "n": 2}


def later(monkeypatch, seconds):
    real = bingx.time.time
    monkeypatch.setattr(bingx.time, "time", lambda: real() + seconds)


def closed_frax():
    sent = run([dict(FRAX), {}, {}, {}])
    assert "-2.39 USDT" in sent[0] and "estimate" in sent[0]
    return bingx._read_state()["last_closed"][0]


def test_a_result_that_was_a_guess_is_put_right(monkeypatch):
    first, asked, sent = closed_frax(), [], []
    monkeypatch.setattr(bingx, "_income", lambda sym, start, end=None: asked.append((sym, start, end)) or dict(TRUE))
    bingx._again(sent.append)
    assert not asked and not sent                                   # not at once: BingX books it a little later
    later(monkeypatch, 61)
    bingx._again(sent.append)
    r = bingx._read_state()["last_closed"][0]
    assert abs(r["net"] + 3.5763) < 1e-6 and r["known"] and r["how"] == "stop loss" and r["ts"] == first["ts"]
    assert abs(r["exit"] - 0.5888) < 1e-4
    assert len(sent) == 1 and "-3.58 USDT" in sent[0] and "not -2.39" in sent[0] and "your stop loss was hit" in sent[0]
    assert asked == [("FRAX-USDT", first["since"], first["ts"] + 5000)]          # a new trade in the coin is not counted in
    bingx._again(sent.append)
    assert len(asked) == 1
    later(monkeypatch, 301)
    bingx._again(sent.append)
    assert len(asked) == 2 and len(sent) == 1                       # read again, the same: no second message


def test_it_stops_asking_after_the_last_time_but_not_while_bingx_is_down(monkeypatch):
    closed_frax()
    asked, sent = [], []
    monkeypatch.setattr(bingx, "_income", lambda *a: asked.append(a))
    later(monkeypatch, 2000)
    for _ in range(3):
        bingx._again(sent.append)
    assert len(asked) == 1                                          # once a minute, not every 2 seconds
    for _ in range(2):
        later(monkeypatch, 61)
        bingx._again(sent.append)
    assert len(asked) == 3
    later(monkeypatch, 61)
    monkeypatch.setattr(bingx, "_income", lambda *a: asked.append(a) or dict(TRUE, n=0))
    for _ in range(3):
        bingx._again(sent.append)
    r = bingx._read_state()["last_closed"][0]
    assert len(asked) == 4 and not sent and r["net"] == -2.39 and not r["known"]


def test_a_close_stored_before_the_update_is_mended_once(monkeypatch):
    ts = int((bingx.time.time() - 5 * 3600) * 1000)
    old = {"symbol": "FRAX-USDT", "side": "short", "entry": 0.5148, "exit": 0.5644, "move": -9.6, "net": -2.39, "fee": 0.0, "fund": 0.0,
           "roe": -478.0, "how": "", "known": False, "ts": ts}
    other = dict(old, symbol="DOGE-USDT", ts=ts - 3 * 86400000, net=-0.03)
    third = dict(old, symbol="INJ-USDT", ts=ts - 1000)
    bingx._write_state({"positions": {}, "last_closed": [other, old, third]})
    booked = {"FRAX-USDT": TRUE, "INJ-USDT": dict(TRUE, n=0, pnl=0.0)}
    monkeypatch.setattr(bingx, "_income", lambda sym, *a: booked.get(sym))
    sent = []
    bingx._again(sent.append)
    bingx._again(sent.append)
    a, b, c = bingx._read_state()["last_closed"]
    assert c["net"] == -2.39 and not c["known"]                     # nothing booked: the guess stays, not a zero
    assert len(sent) == 1 and abs(b["net"] + 3.5763) < 1e-6 and b["known"] and a["net"] == -0.03 and a["reads"] == b["reads"] == 3


def test_a_stop_that_slipped_is_still_the_stop():
    def how(side, exit_px, **kw):
        p = dict(FRAX["FRAX-USDT|SHORT"], side=side, entry=100.0, amt=1.0, **dict({"sl": 0.0, "tp": 0.0, "liq": 0.0}, **kw))
        pnl = (exit_px - 100) * (1 if side == "LONG" else -1)
        return bingx._close_record(p, {"pnl": pnl, "fee": 0.0, "fund": 0.0, "liq": False, "n": 1})["how"]
    assert how("SHORT", 115, sl=110.0) == how("LONG", 85, sl=90.0) == how("SHORT", 109.5, sl=110.0) == "stop loss"
    assert how("SHORT", 105, sl=110.0) == how("LONG", 95, sl=90.0) == how("SHORT", 105) == ""       # closed by hand on the way
    assert how("LONG", 121, tp=120.0) == how("SHORT", 79, tp=80.0) == "take profit" and how("LONG", 110, tp=120.0, sl=90.0) == ""


def test_a_missing_stop_is_looked_at_twice(monkeypatch):
    stop = {"type": "STOP_MARKET", "stopPrice": "0.02655"}
    answers, asked = [], []
    monkeypatch.setattr(bingx.time, "sleep", lambda s: None)
    monkeypatch.setattr(bingx, "_get", lambda *a, **k: asked.append(1) or answers.pop(0))
    answers[:] = [{"orders": []}, {"orders": [stop]}]
    assert bingx._tpsl_sure("HOME-USDT") == (0.0, 0.02655) and len(asked) == 2
    answers[:] = [{"orders": [stop]}]
    assert bingx._tpsl_sure("HOME-USDT") == (0.0, 0.02655) and len(asked) == 3
    answers[:] = [{"orders": []}, {"orders": []}]
    assert bingx._tpsl_sure("HOME-USDT") == (0.0, 0.0)
    answers[:] = [{"orders": []}]
    assert bingx._tpsl("HOME-USDT") == (0.0, 0.0) and len(asked) == 6      # the check every 2 seconds asks once


def test_the_status_for_him_looks_twice_before_it_says_there_is_no_stop(monkeypatch):
    stop = {"type": "STOP_MARKET", "stopPrice": "0.02655"}
    answers = [{"orders": []}, {"orders": [stop]}]
    monkeypatch.setattr(bingx.time, "sleep", lambda s: None)
    monkeypatch.setattr(bingx, "_creds", lambda: ("k", "s"))
    monkeypatch.setattr(bingx, "_balance", lambda: {"equity": "200"})
    pos = {"symbol": "HOME-USDT", "positionAmt": "1811", "positionSide": "SHORT", "avgPrice": "0.013", "markPrice": "0.014", "leverage": 20}
    monkeypatch.setattr(bingx, "_positions", lambda: [pos])
    monkeypatch.setattr(bingx, "_get", lambda *a, **k: answers.pop(0))
    assert "stop loss 0.02655" in bingx.bingx_trade_status()


def test_a_position_the_bot_closed_itself_is_not_called_closed_by_hand(monkeypatch):
    """30 Dec: "it was closed (manually, or by a trigger I could not identify)" came right after "the trader closed, so I did"."""
    from jarvis.skills import autotrade
    monkeypatch.setitem(autotrade._by_me, "BTC-USDT|long", bingx.time.time())
    sent = run([dict(POS), {}, {}, {}])
    assert "closed: I closed it myself" in sent[0] and "manually" not in sent[0]
    assert bingx.last_closed()[0]["how"] == "me"
    monkeypatch.setattr(bingx, "AGAIN", (0,))                    # the exact result is read later: the reason stays
    monkeypatch.setattr(bingx, "_income", lambda *a: {"pnl": -20.0, "fee": 0.0, "fund": 0.0, "liq": False, "n": 1})
    more = []
    bingx._again(more.append)
    assert bingx.last_closed()[0]["how"] == "me" and "I closed it myself" in more[0]


def test_a_liquidation_is_never_called_a_close_of_the_bot(monkeypatch):
    from jarvis.skills import autotrade
    monkeypatch.setitem(autotrade._by_me, "BTC-USDT|long", bingx.time.time())
    snaps, sent = iter([dict(POS), {}, {}, {}]), []
    monkeypatch.setattr(bingx, "_snapshot", lambda: next(snaps))
    monkeypatch.setattr(bingx, "_income", lambda *a: {"pnl": -50.0, "fee": 0.0, "fund": 0.0, "liq": True, "n": 1})
    monkeypatch.setattr(bingx, "_balance", lambda: {"equity": "60"})
    for _ in range(4):
        bingx._cycle(sent.append)
    assert "LIQUIDATED" in sent[0]


def test_an_old_close_of_the_bot_says_nothing_about_a_new_position(monkeypatch):
    from jarvis.skills import autotrade
    monkeypatch.setitem(autotrade._by_me, "BTC-USDT|long", bingx.time.time() - 3600)
    monkeypatch.setitem(autotrade._by_me, "BTC-USDT|short", bingx.time.time())
    assert "manually, or by a trigger" in run([dict(POS), {}, {}, {}])[0]


def test_the_status_uses_what_the_watcher_has_just_read(monkeypatch):
    """Asking BingX again for each position made him wait; a stop that was seen half a minute ago is still there."""
    asked = []
    monkeypatch.setattr(bingx, "_creds", lambda: ("k", "s"))
    monkeypatch.setattr(bingx, "_balance", lambda: asked.append("balance") or {"equity": "200"})
    pos = {"symbol": "HOME-USDT", "positionAmt": "1811", "positionSide": "SHORT", "avgPrice": "0.013", "markPrice": "0.014", "leverage": 20}
    monkeypatch.setattr(bingx, "_get", lambda path, *a, **k: asked.append(path.rsplit("/", 1)[-1]) or (
        [pos] if "positions" in path else {"orders": [{"type": "STOP_MARKET", "stopPrice": "0.02655"}]}))
    bingx._levels.clear(), bingx._last.clear()
    bingx._cycle(lambda t: None)                                 # the watcher's look
    del asked[:]
    assert "stop loss 0.02655" in bingx.bingx_trade_status() and asked == ["balance"]
    assert "stop loss 0.02655" in bingx.bingx_trade_status() and asked == ["balance"]
    bingx._levels["HOME-USDT|SHORT"] = (bingx.time.time() - 60, 1811.0, (0.0, 0.02655))           # too long ago: asked again
    bingx.bingx_trade_status()
    assert asked == ["balance", "openOrders"]
    for amount, seen in ((1811.0, (0.0, 0.0)), (900.0, (0.0, 0.02655))):       # "no stop" is never taken on trust; the position has grown
        del asked[:]
        bingx._levels["HOME-USDT|SHORT"] = (bingx.time.time(), amount, seen)
        bingx.bingx_trade_status()
        assert asked == ["openOrders"]
    bingx._levels.clear(), bingx._last.clear()


def test_which_questions_are_about_his_trades(monkeypatch):
    """Then his account is read before the model is asked."""
    monkeypatch.setattr(bingx, "_creds", lambda: ("k", "s"))
    monkeypatch.setitem(bingx._last, "positions", (0, [{"symbol": "HOME-USDT"}, {"symbol": "NCSKANTHROPIC2USD-USDT"}]))
    yes = ("home", "What's your opinion on home? Should I close it or hold it?", "okay, what are my trades?", "I want a large profit",
           "our stop, can you check where it is", "HOME'u kapatayım mı", "anthropic ne durumda", "bakiyem ne kadar", "işlemlerim nasıl",
           "liq olur muyuz", "stopum nerede")
    no = ("what's the weather in Paris?", "remind me at nine", "günaydın", "who won the match", "how long is the exam")
    assert [t for t in yes if not bingx._about_his_trades(t)] == [] and [t for t in no if bingx._about_his_trades(t)] == []
    assert bingx.AHEAD == [(bingx._about_his_trades, bingx.bingx_trade_status)]
    monkeypatch.setitem(bingx._last, "positions", (0, []))
    assert not bingx._about_his_trades("home")                   # he holds none: then it is a word
    monkeypatch.setattr(bingx, "_creds", lambda: ("", ""))
    assert not bingx._about_his_trades("what are my trades?")    # no BingX key: nothing to read
