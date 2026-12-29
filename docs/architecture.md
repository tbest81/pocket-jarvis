# Architecture

## Server (`server/`)

```
main.py              loads the skills, starts their background jobs, serves the API
jarvis/config.py     settings (all personal values come from DATA/.env), model chains, time limits
jarvis/api.py        local HTTP API: POST /ask, GET /status (laptop HUD), plus routes added by skills
jarvis/brain.py      one question -> one answer: direct commands, prompt, model + tools, honesty checks, history
jarvis/llm.py        Gemini: racing several models, skipping models whose quota ran out, our own tool loop
jarvis/prompt.py     the single system prompt, built in a fixed order from the persona, rules, skills and memory
jarvis/claims.py     detects "I did X" sentences and live-data questions that need a tool behind them
jarvis/registry.py   loads skills in a fixed order; tool names must be unique or startup stops; a skill may add a NOW
                     line (e.g. "real orders are on") that is asked again for every prompt
jarvis/memory.py     facts he asked Jarvis to remember; save_memory refuses when his message did not ask for it
jarvis/events.py     problems noticed at runtime, for the self-check
jarvis/storage.py    small JSON files, written atomically, with per-file locks
jarvis/notify.py     sending him a WhatsApp message through the bridge; the last 40 it sent by itself are kept, so the
                     model can say what it did and why (recent_alerts)
jarvis/skills/       one file per area (below)
```

A skill is a plain module that may define:

| name | meaning |
|---|---|
| `TOOLS` | functions Gemini can call (docstring = description, type hints = schema) |
| `RULE` | a line added to the system prompt |
| `COMMANDS` | `(regex, handler)` answered directly, without the model ("usage?", "health?", "close doc") |
| `CLAIMS` | sentences that count as "I did X" only if one of these tools ran |
| `LIVE` | questions that must be answered with a tool (prices, my alerts ...) |
| `ROUTES` / `STATUS` | extra HTTP endpoints / fields of `GET /status` |
| `start(ctx)` | starts a background job; `ctx.notify(text)` sends him a WhatsApp message (False = not taken), `ctx.sure(text)` keeps trying for 6 h (used for money) |

Mail sending is a command, not a tool: `draft_mail` only stores a draft; "send"/"gönder" from him sends it.

Skills: reminders, school, weather, market, bingx, news, web, mail, pc, voice, docs, quiz, copytrade, autotrade,
telegram_watch, usage, health, briefing.

Orders: the model has no order tool. `autotrade` places the copied trades only when he switched it on with a
command (`trade deneme` = BingX test endpoint, `trade canlı` = real orders, `trade dur`, `trade kapat`, `trade kapat COIN`), with its
own trading key (`secrets/bingx_trade.json`). copytrade computes the plan (contract, side, leverage, stop, target)
and the weight. By default (`trade liq 10`) every trade gets 1/(10-1) of the balance, so that alone it is liquidated only
at 10x the price, with room for one addition; their account need not be known. With `trade birebir`: their position (profit / percentage x leverage on the card) as a share of their account (`trade kasa`),
copied as it is once their account is known (`trade birebir`, up to 65% of the balance; a card without a size counts as
their typical one). A share he writes himself ("bakiyenin 8'de 1'i ile açtım") is read by code from the text and beats both.
With `trade pay N` it is capped where the stop costs `trade pay` percent of the balance (5) for the coin, additions included; an unknown size
takes half of the cap. A trade counts only when it is one of the traders' in `JARVIS_TRADERS` (.env; the card, else the X link in the text, else who
wrote the post; a post by the first one himself is always his). Orders are opened only for the followed trader (`trade takip`,
default the first: copying the second one's last six months lost money at 2% and 5% per trade), the other one is reported; a post by one
never closes or changes the copy of the other. The strong models read a post first, others look again at a card that does
not add up. Nothing is opened until its side is sure: the word in the text, the sign of the
profit and the side of the stop must agree with it, otherwise a different model has to read the same side again; if it
does not, the trade is only reported. A trade that was only reported keeps its numbers
for 24 hours: `trade gir COIN` (his own message, no model involved) sends it through the same checks; a yes in other
words only gets that command back. A trade command that is not written exactly ("trade gir ARC LONG") gets a fixed answer that
nothing was done; it never reaches the model, which once made up a decision of its own. Coin names may be one letter long (H).
Contracts BingX closes to the API (`apiStateOpen`) are said so on the card, with the quantity for opening it by hand, and are never
offered. `trade durum` shows a trade that ended by its stop, target or by hand with its result, and everything that closed in the last 7 days with the sum, from the closes `bingx` remembers (the last 30). BingX books a closing
trade a little later than the position is gone, so each result is read again after 1, 5 and 30 minutes, and he is told when it was off.

One trade told in two chats (a trader's own channel and the group) is one trade: every signal remembers the chat it came from.
A card that follows words without an entry only fills the entry in; a chat that has not told the newest event of a trade
yet (its entry, an addition) is only catching up for half an hour, even with other numbers, an entry
one of the chats has shown before is no news, and a cut is never put off; the same
part close within 6 hours and the card of a trade closed less than 6 hours ago open or close nothing when they come from the
other chat; sizes are only compared within one chat (it may be another account of his). A close counts wherever it is told. The prompt says for every open copy
whether its stop is on BingX, from the check that runs every 30 seconds, so that the model never guesses it.
`telegram_login.py ekle` adds a chat and keeps the chosen ones; for a channel it also stores whose it is, because the posts
there do not say so. Every new trade comes as the same card, with the
result at the stop and at the target worked out in code (USDT, ROI on the margin, share of the balance). After the order
is handed over, a thread of its own sends a short comment: a model words it from facts read on BingX, and a sentence with
a number or a claim of an order in it is replaced by one made in code. `trade durum` shows every position open on BingX and who
opened it (he or the bot), and apart from that what the traders posted, with today's price; a
trade that the second trader merely shows from the first one (same coin, side and average) is not listed twice. `trade kontrol` runs the whole chain once with
real money from a made-up post and a made-up close; whatever fails, its position is closed. While autotrade is on, a trade is
announced as a short card (copy_trades also explains to the model how all this works, built from the live settings) without the steps for doing it by hand, and a close says roughly what it brought. A position whose stop the price has reached is taken off the open list. The model is told which positions are open, so "stop oldu" without a coin closes the right one; a
different entry at the current price is a new entry ("again"), an average the price has left is an old addition and is
not copied. A card that shows a smaller position is a cut only after a second reading confirms it.
autotrade turns the weight into coins from the live balance, rounded down, keeps all open copies together under 40% of
the balance at their stops (only with `trade pay`) and all cross positions in the account under 3x the balance (isolated ones and vouchers cannot touch it and do not count), refuses anything above the planned size,
sends a post-only limit entry with the stop attached (one clientOrderId per post, so a re-read post or a lost reply
never opens twice), falls back to a market order only while the price is within 3% of their entry, then reads the
position back: an oversized fill is cut, a missing stop is placed again or the position is closed. A partial close by
them closes the same share of his (rounded down; 95% or more closes it all), a full close closes it.
An entry whose job died on the way (restart, lost connection) is kept as `pending` and finished within 30 s of the next
start: cancelled if it still waits, given its stop check and followed if it was filled. A close is written down as
`closing` before it is tried, checked on BingX afterwards, and tried again every 30 s (later every 5 min) until the position is
gone, so an outage, a shut market or a restart cannot leave a copy open. An empty position list from BingX is not believed
while the copy's stop is still there. Every 30 s the copies are compared with BingX: one that its stop, its target or he
himself closed is forgotten (his next own position in that coin is his), one without a stop is reported. Closing cancels only the
stop and target of that side, never his own orders. A copy he holds stays on the traders' open list, so their close always
finds it; for a coin he opened by hand he is told to close it himself.
A post that cannot be read because Gemini or BingX is down is tried again for 20 minutes. Posts written while the server
was down more than 20 minutes open nothing: what they closed is still closed, and a new trade (up to 12 h old) is told,
so he can still enter it with `trade gir`. The health check reports a Telegram reader that has been silent for 10 minutes.

`server/trader_history.py` (run by hand: `fetch`, `read`, `report`) measures the traders from their old posts with the
same reading and matching code as the live copier and simulates copying them; files in `jarvis-data/history`. Every entry (`legs`) is measured from the price of its own post,
partial closes count at their own price, the same direction in BTC shows how much was only the market, and orders below
BingX's minimum are left out.

### One question, step by step

1. A direct command (`memory?`, `forget 3`, `usage?`, `health?` ...) is answered at once, no model.
2. Otherwise the prompt is built and the question goes to the fast model chain (deep questions — strategy, money,
   long messages, or starting with `think:` — try the strong models first).
3. `llm.run`: the model answers or asks for tools; each asked tool runs once; repeat until there is a text answer.
   Every model step is raced (`HEDGE_AFTER` 2.5 s) and limited (`MODEL_WAIT` 25 s); the whole answer has 45 s.
4. Honesty check: an action claimed without its tool, or a live-data answer without any tool, is retried once
   with a note; a false action claim that survives becomes an honest "I could not do that". Saying that
   it changed its own rules or settings is always such a false claim: no tool does that.
5. WhatsApp and the laptop use the same `/ask`, history, memory and commands, also the exact `trade ...` ones; `via` says where it
   came from (`pc` typed on the laptop, `pc-voice` spoken there, `wa-voice` a voice note, none typed on WhatsApp). On the laptop
   the answer is short and speakable. Notices (cards, closes) are read with `recent_alerts` on both.
6. The answer and question are kept in the history (and an archive that the nightly learning reads when `JARVIS_AUTO_MEMORY=1`; it is off by default).

### One Jarvis on two sides

WhatsApp and the laptop window send the same `/ask`, so model, tools, memory, history and commands are shared. What was still
different until 29 Dec, and is not any more:

- Music, videos and sites are handled on the laptop without the server, for speed. `talk.note` tells the server afterwards
  (`POST /note`), so they are in the same history.
- `GET /status` also carries the last ten exchanges of both sides (`brain.talk`, read from `archive.jsonl`) and the last alerts
  (`notify.last`). `talk.show` puts them into the window: everything when it opens, later what was said on WhatsApp.
- A file or picture dropped on the window or pasted into its text box goes to `/doc`, like one sent on WhatsApp.
- `/voice` works on both. Only the length of the answers differs: on the laptop they are spoken or stand in a small window.

### His day at the laptop

`laptop/activity.py` looks every 5 seconds which program is in front and since when no key was touched, and turns that into spans
`[start, end, kind, name]`. The kind (study, jarvis, trading, video, game, chat, ...) is judged on the laptop from the window
title. No title ever leaves the laptop: a study page is told by the words that made it one ("lecture, chemistry"), any other page
by its kind, an unknown one as "a web page". Adult pages are not recorded at all. A private tab cannot be told from others by its
title, which is why the rule is the same for all. No keys, no pictures. Once a minute the spans go to `POST /activity`; the answer says whether the server wants them (`takibi durdur`) and
gives his subjects (from the saved exams, his plan and `ders kelimeleri`). Until the server says so nothing is looked at.

`skills/activity.py` keeps two weeks and makes of it: one line in every prompt (kinds and minutes, no titles), the tool
`pc_activity`, the answer to "bugün ne yaptım" (code, no model), a summary at `EVENING_TIME` (22:30) and at most three nudges a
day, 90 minutes apart, between 9 and 23 h, only while he is there: something else in an hour of his own study plan, two hours of
something else before an exam, praise after 90 minutes of study, a break after two and a half hours. Claude shows no topic in
its window, so that time is given to study or Jarvis by what he said ("ders çalışıyorum"), what was open around it, or his plan;
otherwise it stays "topic unknown" and is never held against him.

### Loud music

With music from the laptop's own loudspeaker "hey jarvis" was not heard: the call was drowned, so neither another gain nor
knowing his voice would help (tried with the real model). `laptop/echo.py` therefore reads what goes to the loudspeaker
(WASAPI loopback, package `soundcard`), learns with a frequency-domain Kalman filter how it reaches the microphone, and
subtracts it before the wake word and the recording see it. In a computed room, music four times as loud as the voice, 18 of 20 calls
are heard instead of none. Without the package, or when it fails, the microphone is used as before; `voice.log` says how many dB
it takes away.

### Is it a new trade at all?

On 29 Dec the reported trader wrote, without a picture, that he had posted a stop for a coin, had not set it himself and "goes on
carrying it at a loss". The price had just passed that stop, so the short was off the list of open trades, and the model took the
sentence for a new long. The model's guess no longer decides that (`_only_talk`, `_about` in `skills/copytrade.py`):

- A post without a picture is a new trade only when it says long or short and that it is opened now.
- A picture on which nothing tells the direction, of a coin he traded the other way, is about that older trade.
- The same card again after its stop, or "I still hold it", is the older trade too. It goes back on the list, without a stop, so
  that its close is understood.

He is told "no new trade" with the trader's own words. Checked on the 287 posts of six months: every order stayed the same, and
three old positions that had been told as new ones are no longer. `trade unut COIN` takes a report that was read wrongly off the
list; it closes nothing.

### What a trader writes about a trade that is open

The 287 posts of six months were held one by one against what the code would have done. What the words say for certain is now
decided by code after the model has read the post (`_by_the_words`, `_closed_match`, `_handle` in `skills/copytrade.py`):

- "I close the remaining 30% completely" closes all of the copy (it closed 30%).
- One closed and one open card of the same coin ("TP1 is there, I carry the rest") closes nothing, and he is told.
- "I closed the long and went short", posted twice, no longer closes the new short.
- "INJ short, I write it here first" is a new trade although an old one was never told closed, when no copy of that is open.
  With an open copy nothing is doubled.
- A post without a picture cannot have an entry that is not in its words: the model had copied it from the list of open trades.
- Words first, card up to a day later: one trade.

Carried out by itself: opening (the followed trader), additions with a card, part closes, closes. Not carried out: a stop or target
moved later. So that he never has to guess, every post about an open copy that led to nothing is told him with the trader's words
and the command for getting out (`_nothing_done`); so is a post that sounds like a close without saying of what (`_unread`).
A post changed afterwards in Telegram is not seen.

### Old and new trades, and two chats

A trade can be told in the group and in the trader's own channel, minutes or hours apart, with the numbers of two accounts, and the
next trade on the same coin can begin before the other chat has told the end of the last one. What keeps them apart is that inside
one chat posts come in order: every trade remembers which chats have told it (`in`), its last change (`told`), each cut (`cuts`) and
its end (`ended`), and every entry it has shown (`entry`, `at`, `was`). So a close in a chat that has not told the newer trade yet
belongs to the older one (`_older_one`), a card of the other account is no addition for a day (`_catching_up`, up to 3% away), a
trade that is over is not opened by its late card (`_over`), and "I added" never opens anything. When it stays unclear nothing is
bought or sold, and he is told.

`tests/test_two_chats.py` checks this with a made-up trader whose real positions are known: about 9000 openings on 30 coins, half of
everything told twice. Steps that did something wrong with money: 1 in about 130 before 29 Dec, 1 in some thousands since. The
reading of the posts by the model is taken as right there; it is not measured by this test.

### How well the cards are read, and the diary

29 Dec: the 61 cards the first trader posted in six months were held against what the weakest model had read from them. Side, coin
and leverage were right on all 61; of the 122 entries and prices 120 were, and both misses were a thousands comma taken for a
decimal point (`_thousands` corrects those). The other 9 pictures were the trader's portrait, from the preview of a link. They counted as a picture, so a
post with only that skipped the rule for posts without a card. `_by_the_words` now sets `no_card`: no leverage, no profit and no
price that is not already in the text or known from an earlier trade of that coin. The 287 posts give the same orders as before.

`copytrade_posts.json` keeps the last 300 posts: the text, what was read, what was decided, the first line of what was told, and
the error when the reading failed. `auto()` writes it after the orders are on their way, and a failure there is only logged.
`trade günlük` (or `trade günlük 15`) shows them. "karar" is the decision; whether BingX filled it comes in its own message.

### Was he really called?

The "hey jarvis" detector on the laptop is small and the microphone quiet: real calls score 0.34-0.93, and on 29 Dec talk in the
room scored 0.35 and 0.49, so a weak score alone does not tell them apart. The two seconds that woke him are therefore sent along
with the command. From a score of 0.6 on (`SURE` in `audio.py`) he is believed. Below it the server looks for the name
(`transcribe(..., wake=True)`): the model only writes down what it hears (`WAKE_PROMPT` in `skills/voice.py`), and `CALLED` finds
the name, also as his accent makes it sound ("Carvis"), at the start, after "hey" or after a full stop. Without it the answer is
`called: false`, nothing is said, and `voice.log` has the line "not called" with what was heard instead. This is one request, as
before. (In the first version the model itself judged; it refused two calls with scores of 0.94 and 0.92.)

### When the talk is over

After an answer Jarvis listens for a few seconds without being called, so that one can simply go on talking. A sentence made only
of closing words ("okay, thank you Jarvis", "that's all for today", "teşekkürler, bu kadar"; `farewell` in `speech_text.py`) ends
that: he says one short line, which needs no model, and waits for the next "hey jarvis". "Thanks, and what about ARC?" goes on. A
"no, thanks" to his own question still goes to the server first, because a trade may be waiting there for the answer.

### Trade commands said aloud

A microphone can mishear, so `spoken.py` stands in front of every spoken message: "trade kapat HOME", but also "close HOME" or
"enter the DOGE trade", is turned into the exact command and said back with what it would do ("close HOME short, now about -2.59
dollars. Yes or no?"). Only a plain yes as the very next message, within 2 minutes and in the same place, carries it out; the same
goes for every command that changes a setting. No model is involved. A typed command goes through at once. The
commands and coins are in no dictionary, so when the first transcript mentions a trade or one of his coins, the recording is
transcribed once more, now with their names in the prompt. The first time the prompt does not know them: when it did, it wrote
"trade durum" for a word it could not make out.

### Background jobs

market (prices every 1 s, alerts every 5 s), bingx (positions every 2 s; a close counts only after 3 missing
snapshots), reminders, school countdowns, mail alerts, usage warnings, telegram_watch (chosen groups, at
once; each new trade becomes a copytrade instruction sized from his BingX balance, and an order when autotrade is on), health (every 5 min), heartbeat (every 2 min, below), briefing (morning brief and nightly learning). Messages that cannot be delivered because WhatsApp is down are retried.

### When BingX cuts the account off

BingX counts the questions of the whole account (both keys together). On 28 Dec, with a few positions open and the laptop
screen on, about 740 in 5 minutes were too many, and it refused everything for 5 minutes, twice (error 100410, "retry
after ..."). Now:

- **Fewer questions**, about a third: the screen uses what the watcher read last, the balance on it is up to 10 s old, and the
  stop of an unchanged position is read every 30 s instead of every 2 s. After a refusal the watcher looks every 5 s for 6 hours.
- **`bingx.busy_for()`** is known to both keys: until BingX answers again nothing is asked. Prices are public and go on.
- **Orders wait instead of failing** (`autotrade._wait_free`), and he is told once. An entry that waited is measured at the
  price of then, so the 3% rule and the stop check are true; an order that was already sent is never sent again (`_recover` looks it
  up). A close is written down before it waits. His stops are orders on BingX and work all the time.
- A stop that could not be read is never reported as missing.
- `trade durum` shows the wait; two refusals within an hour are a problem in `health?`.

### When BingX is busy, silent or wrong

29 Dec, a last look for what nobody had thought of. Five things were wrong; each was first reproduced on the fake exchange:

- An addition after the price had moved more than about 8% looked "larger than planned", because the old part was counted with its
  old value in USDT; some of it was closed again. Now it is counted in coins.
- BingX can refuse a cancel with "system busy". The waiting limit order was then left there beside the market order that replaced
  it, and both could fill. `_cancel` tries until BingX shows the order as over; until then nothing else is sent.
- The stop of an entry keeps its amount after a partial close, and BingX refuses closing orders larger than the position (codes
  101290 and 110203; its documentation does not say what happens to a stop that is triggered). `_fit` puts a second stop at the
  same price that closes whatever is there (`closePosition`) and cancels nothing for it.
- An empty list of positions while an entry was being made forgot an open copy, so the trader's close would have found nothing.
- What was left of an old trade (its stop, or a close still waiting to be done) could hit the next one in the same coin.

And in `telegram_watch.py`: messages come newest first, 200 at a time, so after an outage the older posts of a busy group were passed
over. A full page is now read again up to 3000.

`tests/test_faults.py` makes the exchange fail at random and ends the process in the middle of a job; after ten calm minutes no order
may be left waiting, no position may be larger than planned, unwatched or without a stop, and what was closed must be closed.

### The whole chain at once

Each part had its own tests, and still every look found something, because the faults were between the parts.
`tests/test_whole_chain.py` runs all of it together: posts in both chats, the watcher, the decision, the orders, the exchange, with
failures at any call and the process ending anywhere, also at every write to disk. What the trader really has is known, so it can be
said whether the copies follow him. On 29 Dec it found:

- "INJ short" written again weeks later, without a card, had the same order id as the first time, so the order was taken for a
  repeat and left out without a word. The id now comes from the number of the Telegram message (`uid`).
- A restart between the decision and the order left "Giriyorum" as the last thing he heard. `begin()` writes down what was decided
  before the post is remembered as done, and `_cut_off()` tells him what never went out. It only tells; nothing is sent late.
- An entry interrupted by an outage of more than ten minutes was given up after a single failed look, and the open position with it.
  Now it takes ten tries before he is asked to look too, and Jarvis goes on trying for a day.

What stays open, on purpose: when a close is told only in the chat that has never told the trade, and the trade before it on that
coin ended within a day, it cannot be known which of the two is meant. Nothing is closed then, and he gets the command for it.

### When the server itself is down

Everything above reaches him through this server, so a dead server would be silent. `health` therefore sends a signal to
`JARVIS_HEARTBEAT_URL` (a healthchecks.io check, period 5 min, grace 5 min) every 2 minutes; when it stops for 10 minutes that
service mails him. The first signal waits 2 minutes, so a Jarvis that crashes at every start does not look alive. The
signal is `/fail` with one fixed sentence when WhatsApp has been cut off for 10 minutes (the bridge answers an empty `/media`
with 503 then) or the self-check has been stuck for 20; it never carries personal data. If the watcher does not take the
signal for 30 minutes he is told on WhatsApp, and `health?` always shows the last one. A restart or an update is too short
to raise an alarm. While the server is down the stops on BingX stay, but closes of the traders are only seen when it is back.

## WhatsApp bridge (`bridge/`)

Node + Baileys, linked to a spare number. Only the owner's private messages reach Jarvis. Text goes to `/ask`;
voice notes go to `/transcribe`, the transcript is shown, and the answer comes back as a voice note (`/tts`);
PDFs and photos go to `/doc`. Jarvis pushes messages through `127.0.0.1:8767` (`/send`, `/say`, `/media`);
while WhatsApp is disconnected, text messages are queued.

## Laptop (`laptop/`)

| file | what it does |
|---|---|
| `jarvis_app.py` | the main loop: wait for "hey jarvis", record, run a local command or ask the server, speak; starts the window |
| `echo.py` | takes the laptop's own music out of the microphone sound |
| `activity.py` | which kind of program is in front and for how long, for the server's `skills/activity.py` |
| `talk.py` | what makes the window and WhatsApp one Jarvis: noting local commands, showing both conversations, files and pictures |
| `audio.py` | microphone stream, recording a command, the openWakeWord "hey jarvis" detector (loaded without its training libraries, which made start-up slow), playing answers |
| `server_link.py` | SSH tunnel to the server, `/ask`, cloud speech-to-text and text-to-speech |
| `speech_text.py` | text rules: misheard words, command patterns, cleaning an answer for speech |
| `common.py` | settings from `laptop.env`, the log, the shared `STATE` the HUD draws |
| `bubble.py` | the short notice bubble at the top of the screen |
| `instance.py` | one Jarvis at a time; opening it again brings the running window back |
| `notices.py` | WhatsApp alerts (pushed by the server to `/notify`) slide in at the top in Jarvis's own bubble with a chime, also when the HUD is hidden, and stay in a small scrolling Notifications box under the JARVIS title |
| `jarvis_hud.py` | the full-screen HUD fed by `GET /status` |
| `local_commands.py` | Spotify, YouTube, apps, volume, "wake up" — English and Turkish; `music_on()` tells the main loop that a song can be heard: then there is no window in which he can go on without "hey jarvis", or the song would be taken for him |
| `pc_remote.py` | token-protected API the server uses (reverse SSH tunnel) for WhatsApp PC control |

Values that change while the app runs (the microphone stream, the wake-word model, the tunnel) live in one module
and are always reached through it (`audio.stream`, `server_link.tunnel`); a test checks that.

## Settings and secrets

| where | what |
|---|---|
| server `jarvis-data/.env` | Gemini key, owner name, city, time zone, bill reminder, address of the outside watcher |
| server `secrets/` | BingX (read-only), ElevenLabs, Tavily keys, the PC token |
| server `secrets/telegram.json` | Telegram login and the chosen groups, made by `telegram_login.py` |
| server `wa/config.env` | owner and bot numbers |
| laptop `jarvis-data/laptop.env` | server address, Spotify / YouTube / Google client ids |

None of these are in the repository.
