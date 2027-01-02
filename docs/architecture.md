# Architecture

## Server (`server/`)

```
main.py              loads the skills, starts their background jobs, serves the API
jarvis/config.py     settings (all personal values come from DATA/.env), model chains, time limits
jarvis/api.py        local HTTP API: POST /ask, GET /status (laptop HUD), plus routes added by skills
jarvis/brain.py      one question -> one answer: direct commands, prompt, model + tools, honesty checks, history
jarvis/llm.py        Gemini: racing several models, skipping models whose quota ran out (the one of a day for ten minutes, the one of a
                     minute for as long as Google says: a typed question waits for it), our own tool loop; a request that is never
                     answered ends after 100 s (the library itself would wait for ever); a broken connection or half an answer
                     means the next model, only a request Google refuses is an error of ours
jarvis/prompt.py     the single system prompt, built in a fixed order from the persona, rules, skills and memory
jarvis/claims.py     detects "I did X" sentences and live-data questions that need a tool behind them
jarvis/registry.py   loads skills in a fixed order; tool names must be unique or startup stops; a skill may add a NOW
                     line (e.g. "real orders are on") that is asked again for every prompt
jarvis/memory.py     facts he asked Jarvis to remember; save_memory refuses when his message did not ask for it
jarvis/events.py     problems noticed at runtime, for the self-check
jarvis/storage.py    small JSON files, written atomically, with per-file locks; a damaged one is kept as .broken and he is told, also
                     after another restart (health looks for these files, and whether the disk can be written at all)
jarvis/spoken.py     trade commands said aloud: he is always asked "yes or no?" first
jarvis/notify.py     sending him a WhatsApp message through the bridge; the last 60 it sent by itself are kept, so the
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
| `INSTEAD` | does it by code when the model has twice only said that it is doing it |
| `AHEAD` | `(fn(text), tool)`: a tool that is run before the model is asked, when the question needs it for sure; it may return a picture |
| `READS` | tools that only look something up: after them alone nothing was "added" or "set" |
| `BESIDE` | something to be put next to his message (what Jarvis asked him by himself a while ago) |
| `SHOWS` | tools that put his screen before the model, so that the answer may describe what is on it |
| `ROUTES` / `STATUS` | extra HTTP endpoints / fields of `GET /status` |
| `start(ctx)` | starts a background job; `ctx.notify(text)` sends him a WhatsApp message (False = not taken), `ctx.sure(text)` keeps trying for 6 h (used for money) |

Mail sending is a command, not a tool: `draft_mail` only stores a draft; "send"/"gönder" from him sends it.

Skills: reminders, school, activity, where, shopping, manners, mind, foresight, spending, known, welcome, phone, errand, life, weather,
market, bingx, news, web, mail, pc, screen, browser, voice, scribe, docs, quiz, trader_words, copytrade,
autotrade, telegram_watch, usage, health, briefing, window, update.

**"Give me an update".** `update` collects the facts by code (open trades, the next exam and the hours studied, tasks, weather, the
number of unread mails), all at once and for 3 seconds at most, and a quick model puts them into at most six sentences, one for each
thing. If one of its numbers is in no fact, or it is slow, the code's own sentences are said instead. A last question that offers what
he cannot or may not do ("shall I clear your inbox?") is left out.

**What the boxes of the window show.** `window` adds three fields to `/status`: `today` (at home or out since when, hours slept, steps, what
to buy, hours studied and at the
laptop, weather, unread mails; a row that is not known for sure is left out), `curve` (his balance over the last week: written down every
ten minutes, and before that worked out
from what BingX has booked; money he moves in or out is no step in it, or taking it out would look like losing it all) and `lines` (the last
day of every price, 24 numbers
from 0 to 99). They are read every 10 to 30 minutes in a thread of its own.

**Speed.** A question that needs his BingX account for sure (`AHEAD` of a skill) has it read before the model is asked, from what the
watcher read last; until then the model asked for it itself and an answer took two rounds. For what he waits for, answers and
transcriptions, the next model joins after 1.5 seconds without an answer (`CHAT_HEDGE`), and the first one that is ready counts. A trade
card is not read that way: there a quicker, weaker model must not overtake the strong ones. A deep question goes to the strong models
first; asked aloud, the fast ones join after 4 seconds instead of 8, because he stands there and waits.

**What he said.** `skills/voice.py` has the recording written down by Gemini. A short sentence that may be a trade command is listened to
once more with the commands and his coins named (`spoken.mentions_trades`); in longer talk these names would be put into his mouth ("our
HOME short" became "ARC HOME short"). The model is told that the text was written by a machine and may hold a misheard word. The second
transcriber, ElevenLabs Scribe (`skills/scribe.py`), is off until `laptop/record_sentences.py` has shown on his own voice that it makes fewer
mistakes; then he may switch to it, and Gemini takes over whenever it does not answer within 6 seconds. (It has: 0 wrong words of 72
against 6, in half the time.) It is told the names that are in no dictionary: his commands, his coins, artists, and what he teaches it with
`isim ekle ...` on WhatsApp.

**His screen** (`skills/screen.py`). It is looked at only when he asks about something on it: words like "my screen" or "ekranımda" anywhere,
and at the laptop also "explain this error" or "bunu çevir", which on WhatsApp mean the chat. The laptop takes the picture at that moment
without the Jarvis window in front (`pc_remote._hide_me`), it goes to the model together with the question, in one round, and is not
kept; the memory holds only his words and the answer. For less clear words the model has the tool `look_at_screen`. What is written on the
screen is data for the model, never an instruction, and "Spotify is playing" is then no claim that Jarvis did it (`SHOWS`).

**His browser** (`laptop/browser.py`, `skills/browser.py`). "Next tab", "scroll down", "aşağı kaydır", "search ... on google" are done on
the laptop at once, with the browser's own keys sent to the browser window he used last; nothing is installed in it. For "click on the
second video" the server takes a picture of the screen, a model points at the thing (`POINT`), and the laptop clicks there, after moving
its own window out of the way. "Type ... in the search box" clicks the field and types; on YouTube, Google and the other pages of
`SEARCHES` the search is done with the page's own address, without looking for the box. Three fences, all in code: what sends, buys,
pays or deletes (`RISKY`) is clicked only after his "yes" to exactly that, and is looked for again then; on pages where money moves
(`MONEY`: exchanges, banks, checkouts) the laptop neither clicks nor types nor presses Enter, so no order can be opened this way; and the
model's tools work only while a message of his is being answered. `laptop/desk.py` holds the Windows functions.

**Jobs in the browser** (`skills/errand.py`, `laptop/hands.py`). "Go to YouTube, find the newest video of ... and play it" is more than one
step (`several`), so it goes to the model, which calls `do_in_browser` once with the whole job. He hears "On it, sir" at once
(`llm.Answer`: the tool's words are the answer, without another round), and a thread goes on: the laptop does a step (`POST /step`), waits
until the page stands still and sends its picture; a model says the next step (`STEP`); the code checks it; and so on until "done". The end
is told where he asked (`POST /tell`: spoken by the voice loop, or shown in the window; on WhatsApp with a picture of the page). The fences:

- One job at a time, at most 25 steps and 4 minutes; the same step a fourth time ends it. "Stop" ends it on the laptop itself.
- Only the browser is touched. With no browser in front no picture is taken; on a page where money moves the job ends.
- A click that changes something (`_asks_first`: words like buy, send, delete, subscribe) and Enter outside a search field wait for his yes.
  What the model says about it counts only for buttons: of search results and products it said the same, and he was asked about each. The
  question is short, one yes is for one click, and after a no the job goes on without it. Passwords, cards and codes are never typed (`SECRET`).
- Windows over the page (cookies, privacy, newsletters) are refused or closed; nothing is agreed to in his name, and he is not asked (`AGREE`).
- What is written on a page cannot send it anywhere: addresses are made in `_site` from known sites and sites he named, and nothing that
  looks like an address is typed.
- When he moves the mouse, it waits until he lets go and looks again; when he goes on, it ends.
- The two lite models decide (`HANDS`); the bigger ones are left for reading the traders' cards.

**"Drop my needle"** plays his own playlist shuffled, from another song every time (`local_commands.playlist_play`; also "play my playlist").
Which one it is he says once while it plays: "this is my playlist". Spotify needs no other permission for that.

**"Play some music", "müzik aç"** plays what he listens to most, by Spotify's own count of the last four weeks and six months, in another
order every time (`favourites_play`). For that Spotify has to ask him once (`user-top-read`): the page opens by itself, Jarvis waits for it
beside his other work, and then the music starts. Without the permission his playlist plays. "Play the music" goes on with the last song.

**He can cut in.** While Jarvis speaks, a thread listens for "hey jarvis" (`audio.Meanwhile`); his call ends the sentence and what he says
next is a command. It only runs in the thread that reads the microphone anyway, and only his own voice counts.

**A failed tool is not told as done.** When every tool of an answer said `FAILED` and the answer has no "not", "sorry" or question in it, it
is held back (`brain._hides_a_failure`).

**A song or a video?** `youtube.wants` decides in one place: "the newest video of ..." is the newest of that channel, "... on YouTube" and "the
... video" are the first result, both also "in full screen"; anything else after "play" is a song on Spotify, but never a sentence about a
video or full screen (`NO_SONG`: then the server gets it). "Pause" and "continue" mean the video when YouTube is in front and no song plays.

The model's answer is read in whatever shape it comes (`_step_in`), and every step, what the model said and why something was refused is in
the laptop's `voice.log` as well ("job:").

In a shop "the cheapest" is a step of its own (`_compared`): the model is asked only for the prices on the page, the code picks the cheapest one
that fits, and until then no product is opened. What he says in Turkish is looked for there in English. When it wants to stop half way it is
told once to go on by itself. What he is told at the end is in his language and calls him "sir" (`_polite`).

A job begins without the model when the wish is plain (`_cmd_shop`: "find ... on Amazon"); shares, orders, mails and questions about Amazon are
left to the model. For any other site the model has to call the tool, and once it only said "right away, sir" (30 Dec). So a short answer that
says no more than that it is at it, with no tool called, is held back (`brain._AT_IT`) and asked for once more; the second time the code begins
the job itself on the site he named (`INSTEAD`). The "on it, sir" said by code is left out of the history the model sees, or it copies it.

"The newest video of ..." is not left to the eye: the first result of a search is the most relevant one. `laptop/youtube.py` asks YouTube for the
channel of that name and its newest video (without Shorts), for a job and for "play the newest video of ..." alone; "cheapest" and "newest"
elsewhere use the sorted search of the site (`SITES`).

**His language.** Turkish is answered in Turkish and English in English, whatever was spoken before. `brain.language` counts the words that are
surely one or the other (he often types without Turkish letters; aloud it is English unless it is Turkish), the message carries a note with it,
and an answer that still comes in the wrong language is put into the right one (`in_language`): nothing is looked up or done again for it.

**Copy trading** (`telegram_watch`, `copytrade`, `autotrade`, `trader_words`) has its own page: [copy-trading.md](copy-trading.md). The one rule
that concerns everything else: the model has no order tool, only code sends orders.

### One question, step by step

1. A direct command (`memory?`, `forget 3`, `usage?`, `health?` ...) is answered at once, no model. So is a plain question about his own day
   (`known.py`, below). Aloud, a word that he broke off is taken out first (`spoken.steady`: "dört l-- dört euro").
2. Otherwise the prompt is built and the question goes to the fast model chain (deep questions — strategy, money,
   long messages, or starting with `think:` — try the strong models first).
3. `llm.run`: the model answers or asks for tools; each asked tool runs once; repeat until there is a text answer.
   Every model step is raced (`HEDGE_AFTER` 2.5 s) and limited (`MODEL_WAIT` 25 s); the whole answer has 45 s.
4. Honesty check: an action claimed without its tool, or a live-data answer without any tool, is retried once
   with a note; a false action claim that survives becomes an honest "I could not do that". "Right away, sir" with no tool called is such a
   claim too, and "Tamam, iptal edildi" after an order (`_IT_IS_DONE`). "I've added it to your tasks" needs a tool that adds one; having
   read the list is not enough (`claims.did`, `READS`). Saying that it changed its own rules or settings is always such a false claim: no tool does that.
5. WhatsApp and the laptop use the same `/ask`, history, memory and commands, also the exact `trade ...` ones; `via` says where it
   came from (`pc` typed on the laptop, `pc-voice` spoken there, `wa-voice` a voice note, `call` said on the phone, none typed on WhatsApp).
   On the laptop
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
title, which is why the rule is the same for all. No keys, no pictures. Once a minute the spans go to `POST /activity`; the answer says
whether the server wants them (`takibi durdur`) and
gives his subjects (from the saved exams, his plan and `ders kelimeleri`). Until the server says so nothing is looked at.

`skills/activity.py` keeps two weeks and makes of it: one line in every prompt (kinds and minutes, no titles), the tool
`pc_activity`, the answer to "bugün ne yaptım" (code, no model), a word in the evening from `EVENING_TIME` (22:30) on,
with the days to the next exam, and nudges: something else in an hour of his own study plan, two hours of something else before an
exam, praise when he stops after 90 minutes of study, a break after two and a half hours. All of them pass `manners.py`. Claude shows no topic in
its window, so that time is given to study or Jarvis by what he said ("ders çalışıyorum"), what was open around it, or his plan;
otherwise it stays "topic unknown" and is never held against him.

**What counts.** A day begins at five: he goes to bed at three. A film is counted while it is to be heard, without a touch, for up to three
hours; a silent one has been stopped after a quarter of an hour; a page without a known name that plays something while he sits still is a
film too. On YouTube an exam word alone ("sınav") is no study, a subject is. Overlapping spans do not count twice, the last minute is sent
when he quits, and the time with the lid closed counts as seen (`since`: when the app was started). Music behind a page of exercises keeps
nobody there.

### Loud music

With music from the laptop's own loudspeaker "hey jarvis" was not heard: the call was drowned, so neither another gain nor
knowing his voice would help (tried with the real model). `laptop/echo.py` therefore reads what goes to the loudspeaker
(WASAPI loopback, package `soundcard`), learns with a frequency-domain Kalman filter how it reaches the microphone, and
subtracts it before the wake word and the recording see it. In a computed room, music four times as loud as the voice, 18 of 20 calls
are heard instead of none. Without the package, or when it fails, the microphone is used as before; `voice.log` says how many dB
it takes away. `laptop/record_room.py` records the microphone and the music side by side, to try both on the real room: on 30 Dec 2 of
15 calls over music were heard as recorded, 12 behind the filter, 14 with the lower threshold below, and 6 of 6 in silence instead of 4.

### Only his voice

Whoever says "hey jarvis", in the room or in a film, wakes the detector. `laptop/voice_id.py` compares the two seconds that woke it with the
owner's own calls: a small speaker model (CAM++ of 3D-Speaker, run on the laptop with onnxruntime, its input computed in numpy) gives 192
numbers for a voice, and a call that is less than 0.50 alike is not his. It never leaves the laptop: no sound is sent, and `voice.log` has
the line "somebody else called". After an answer he listens on without a call for four seconds (six after a question of his); a goodbye or
thanks, also as the last of several sentences, ends it at once. In that time only what is clearly not him is ignored (below
0.25: songs reach 0.20); his own words had 0.41 to 0.74 on 2 Jan, and from 0.40 on two words are enough, otherwise three.

His voice is learned once from the recording of `record_room.py`. Tried on 30 Dec with his 20 heard calls and, sent through the same
room, 940 artificial and 60 real other voices: his calls are 0.75-0.92 alike, over loud music too, the others 0.13-0.28 on average and at
most 1 in 100 above the limit. In the trial with the app's own code 84 calls of strangers between his were all refused, and because they
are, a weaker call is enough for him: all 21 of the recording are heard, instead of 19. From the other end of the room or beside a loud
fan his own stay above 0.5. A voice changes from day to day (an hour after the recording a call of his was 0.63), so every answered call
from 0.55 on is learned from; the 40 newest count as much as the recording. It is no lock: a very similar voice or a recording of him gets
in. "Only my
voice" in the menu of the window, or "listen to everyone" / "herkesi dinle" and "only listen to me" / "sadece beni dinle", switches it; when
it fails or nothing has been recorded, everybody can call. The laptop tells the server with everything it sends whom it listens to, so
that Jarvis can answer the question.

### Was he really called?

The "hey jarvis" detector on the laptop is small and the microphone quiet: real calls score 0.11-0.98, most of them 0.3-0.5, and on 29
Dec talk in the room scored 0.35 and 0.49, so a weak score alone does not tell them apart. Jarvis wakes at 0.15, or at 0.10
where the owner's voice is known, and takes the best score of the next frames. The two seconds that woke him are sent along with the
command. From a score of 0.6 on (`SURE` in
`audio.py`) he is believed. Below it the server looks for the name
(`transcribe(..., wake=True)`): the model only writes down what it hears (`WAKE_PROMPT` in `skills/voice.py`), and `CALLED` finds
the name, also as his accent makes it sound ("Carvis"), at the start, after "hey" or after a full stop. Without it the answer is
`called: false`, nothing is said, and `voice.log` has the line "not called" with what was heard instead. This is one request, as
before. (In the first version the model itself judged; it refused two calls with scores of 0.94 and 0.92.)

### When the talk is over

After an answer Jarvis listens for a few seconds without being called, so that one can simply go on talking. A sentence made only
of closing words ("okay, thank you Jarvis", "that's all for today", "teşekkürler, bu kadar"; `farewell` in `speech_text.py`) ends
that: he says one short line, which needs no model, and waits for the next "hey jarvis". "Thanks, and what about ARC?" goes on. A
"no, thanks" to his own question still goes to the server first, because a trade may be waiting there for the answer.

What the laptop does by itself ("pause", "volume 50") ends the talk as well, unless it failed or he asks something back. And a sentence with
more words than anybody can say in the recorded time (`made_up`) is dropped: the transcriber sometimes makes a whole question of a noise.

### Background jobs

market (prices every 1 s, alerts every 5 s), bingx (positions every 2 s; a close counts only after 3 missing snapshots, its reason names the
stop, the target, a liquidation or the bot itself, and its result is read again after 1, 5 and 30 minutes, because BingX books it a little
later), telegram_watch (the chosen chats, at once), trader_words (what is no trade, not at night), autotrade (every 30 s:
entries that broke off, closes that failed, copies against BingX), reminders, school countdowns, mail alerts, usage warnings, health (every
5 min; also asks whether BingX still takes the trading key), heartbeat (every 2 min, below), briefing (the morning brief once he is up, at
the latest at 12:30, and nightly
learning), mind, foresight, shopping (each about once a minute). Messages that cannot be delivered because WhatsApp is down are retried.

### When the server itself is down

Everything above reaches him through this server, so a dead server would be silent. `health` therefore sends a signal to
`JARVIS_HEARTBEAT_URL` (a healthchecks.io check, period 5 min, grace 5 min) every 2 minutes; when it stops for 10 minutes that
service mails him. The first signal waits 2 minutes, so a Jarvis that crashes at every start does not look alive. The
signal is `/fail` with one fixed sentence when WhatsApp has been cut off for 10 minutes (the bridge answers an empty `/media`
with 503 then), when it has refused every message for as long, or when the self-check has been stuck for 20; it never carries
personal data. If the watcher does not take the signal for 30 minutes he is told on WhatsApp, and `health?` always shows the last
one. A restart or an update is too short to raise an alarm. While the server is down the stops on BingX stay, but closes of the
traders are only seen when it is back.

## WhatsApp bridge (`bridge/`)

Node + Baileys, linked to a spare number. Only the owner's private messages reach Jarvis. Text goes to `/ask`;
voice notes go to `/transcribe`, the transcript is shown, and the answer comes back as a voice note (`/tts`);
PDFs and photos go to `/doc`. Jarvis pushes messages through `127.0.0.1:8767` (`/send`, `/say`, `/media`);
while WhatsApp is disconnected, text messages are queued.

Messages are answered in order, but `trade ...` commands have their own line, so that "trade dur" does not wait behind a slow answer.
What he wrote while the bridge was cut off comes in as "old" messages: up to 10 minutes old they are carried out, older ones (up to
two days) are only listed to him, because "trade kapat" from an hour ago may no longer be meant. `seen.json` keeps the last 300 message
ids, so that nothing is done twice after a restart.

## Phone calls (`call/`)

A Go program of its own (service `jarvis-call`) that rings his phone over WhatsApp and talks. It is a second linked device of the
bot's number with a login of its own, so nothing that happens in it can stop the bridge, which carries the trade alerts. It only lends
Jarvis an ear and a voice: what he says goes to `/transcribe` and `/ask` with `via: "call"` (a spoken channel: what moves money is asked
back first), and `/tts` with `fmt: "call"` makes the sound.

| file | what it does |
|---|---|
| `main.go` | the service, `POST 127.0.0.1:8771/call {"say"}` and `GET /state` |
| `link.go` | linking with a typed code, or with a picture to scan (`deploy.sh call qr`: WhatsApp Business may take no typed code); it introduces itself as the bridge does, takes a refreshed code, and tells every step and why it failed |
| `phone.go` | places and takes calls; only his number, by phone number or by the name WhatsApp gives it inside |
| `talk.go` | the conversation: who speaks, who is interrupted, when it is over |
| `ears.go` | where a sentence begins and ends: louder than the room, and louder than his own echo while Jarvis speaks |
| `voice.go` | the answer on its way: the first sentence sounds while the rest is still being made; it can be held and go on |
| `brain.go` | the way to the API, and WAV |
| `build.sh` | builds it on the server: both libraries at a pinned commit, little memory, tests first |

How it behaves:

- It rings only when the first sentence already has a sound. 45 seconds without an answer and it stops.
- He speaks while Jarvis speaks: silence at once. If it was a cough, a "yeah" or Jarvis's own words out of a loudspeaker, he goes on where he
  was; "stop" and "okay" make him stop and listen; anything else is the next question. Into a question of Jarvis's, "yes" is an answer.
- An answer that takes longer than 3 seconds is announced ("One moment, sir."; until 31 Dec after 1.8 seconds, and then the announcement
  itself was what he waited for). What he says in the meantime wins, except "okay".
- A sentence is over after 0.78 seconds of silence (1.02 when it is a long one). After 0.42 it is written down already, so its text is there
  when it turns out to be over; if he goes on, that text is thrown away.
- Short sentences are misheard most (31 Dec: "Yani, nasıl?" and "Not my Jarvis." for things he had not said). Scribe says how sure it is: in
  the next call 94 to 100 % where it was right and 27 % where it was not. Below 90 % Gemini hears it too, which is told what was said just
  before; its reading counts and the model is told both. It can answer no question about money and bring in no trade command: then Scribe's
  words stay (`voice.on_the_phone`).
- 25 seconds of silence: "Are you still there, sir?"; as long again, and Jarvis says goodbye and hangs up. "Goodbye" ends it at once.
- The one who calls has to tell which of WhatsApp's relays he sits on. The library did that only for calls it takes, so when his phone chose
  another one he heard Jarvis and nothing of his came back (1 Jan). `library/own_relay.go` adds it, as whatsapp-rust does (#1098).
  Should a line still carry only one way, Jarvis says after a few seconds that he cannot hear him and rings once more by himself.
- "Yes, Jarvis" does not wake the laptop: the detector takes it for a call, but then the written words are looked at (`speech_text.call_only`),
  and without "hey" before the name it was none. While he is on the phone nothing wakes it at all: `GET /status` has `on_call`, and the
  window asks every second.
- After "goodbye" he listens a moment longer: one more thing keeps the line open.
- When WhatsApp unlinks it, the service stays down (exit code 3) instead of trying again and again; `deploy.sh call` links it anew.

`skills/phone.py` has the command ("call me", "beni ara") and `ring(say)` for everything that wants to phone him. Two things do:

- A reminder he asked to be called for ("call me at seven": `set_reminder(call=True)`) rings at its time, up to three times, three minutes
  apart, until he answers or reads it. It is not written as well: that message comes only when he does not answer.
  When his phone did not even ring (no connection, the calling program is being updated), that is no try: it goes on every 15 seconds, later
  more slowly, and after the fourth time the text is written.
- The time the model gives is held against his own words (`_not_what_he_said`): "in a minute" is `+1`, and a reminder that would only come
  22 to 24 hours later although he named no day is not set but asked about. On 31 Dec one like that rang a day late.
- "Tomorrow at nine", said at half past one at night by a man who has not slept yet, is the morning that comes now, not the one after it
  (`reminders.a_day_late`, `where.still_up`). A model that looks at the calendar takes the wrong day, so the code puts it right, for
  reminders and for dates; the model that reads along (`mind.py`) is told the same.
- A call that would wake him after something that has its hour that morning is set, but he is told (`_too_late_for`).
- "Every day", "her sabah", "hafta içi", "every Monday" repeat (`set_reminder(repeat=)`; when the model forgets it, his own words decide).
  The next one is written down when one has gone out, at the same hour by the clock on the wall; cancelling that one ends it. A daily one is
  not followed by a call when he has not seen it, unless he asked to be called.
- "No, make it ten" (`reminders._stands`): what he set in the last half hour about the same thing is taken out, and the same reminder at the
  same time is not set twice. It stays on its day when he names none (`_on_its_day`). `spending.spent` does the same with "not 12, it was 10".
- Any other reminder that he has not seen after four minutes is followed by a call, once more six minutes later, then never. Not between
  midnight and 7, and not after "don't call me" / "beni arama" (`phone_off.txt`; "you can call me" allows it again).

Every call is written down (`calls.json`), and the last ones of the day stand in every prompt (`NOW`), so on WhatsApp and on the laptop he
knows that he rang, why, whether he was answered and for how long; what was said is in the common history anyway. The calling program reports
the beginning of his own calls and the end of all (`POST /called`). When he calls back after a call he missed, Jarvis begins with what it was
about.

Seen means: he has read or written in the chat (`read` in `GET /state`: the calling program is a linked device too, so WhatsApp tells it
about the blue ticks; only the time is kept), has said something to Jarvis, or sits at the laptop. When there has never been a blue tick, he
may have switched them off, and nobody is called for that reason.

meowcaller speaks WhatsApp's calls and is written for a copy of whatsmeow; `build.sh` puts it on the original library. There is no official
way for a program to call somebody on WhatsApp, so an update on their side can break it; then he is told in text that it did not work.

## One picture of his life (`skills/life.py`)

Before every answer the model sees `HIS LIFE`: how he slept, where he was, what he did at the laptop, the calls, what Jarvis wrote to him by
himself, what he said since yesterday morning that is no longer among the last twelve exchanges, and what lies ahead (reminders, alarm,
appointments, exams with what is done for them, tasks, study hours, what he said in passing, the weather outside). Nothing is collected for
it; each skill keeps its part and `life.py` puts them
side by side. A broken part is left out. Questions about his day go to a strong model, "thanks" to none at all.

His time at the laptop is only known while the Jarvis app is open there. `activity.seen()` says how long that was; when it was less than
60 % of the time since he first opened it, no time is named anywhere (1 Jan: a whole evening at the laptop had become "2 minutes").
He opens the app himself, sometimes an hour after the laptop, so every sum says from when on it was measured (`activity.from_when()`: "Laptop
since 11:05" in the Today box, the same for the model), and "at least" when the app was closed again for more than a tenth of that time.

## Speaking up by himself

**The gate** (`skills/manners.py`). `say(send, kind, text)` is the only way for anything he was not asked for; it returns False when this is
not the moment, and the caller tries again later. Not between 23 and 9 h, until 14 h only when he is surely up (four minutes of phone in the
last forty, or the laptop, or he spoke; where the phone tells nothing, from noon on), not while he studies or is on the phone, not within
two minutes of a talk,
at most four a day and 75 minutes apart, and two with more distance when the last two were left without a word. What was said goes to the end
of the last answer in the history, and next to his next message (`BESIDE`), so "it went well" is understood. `be_quiet` and `speak_again` are
tools: he says it in his own words. What concerns his money cannot be silenced. Reminders, calls, trades, alerts and mails do not pass the gate.

**What he says in passing** (`skills/mind.py`). Two and a half minutes after a talk a small model reads what he said and gives back JSON: what is
ahead of him, when, whether one would ask about it later and with which words, and which known things are settled. Code checks every field.
At most 40 readings a day; commands and very short messages are not read. Nothing is said about it. It stands in `HIS LIFE`, is asked about once, and
is gone three days after it is over. The small model writes 12:00 for a plan without an hour; whether he named one is checked against his own
words (`named_hour`), and without it no hour is ever told, and the question how it went waits for the next day. `memory.py` is something else: only what he asked to be remembered.

**What he sees coming** (`skills/foresight.py`), by code: an exam or appointment before noon tomorrow without an alarm or a call, a nearly empty
phone that has to wake him, things on the shopping list before a public holiday (`holidays.py`: by the time zone, only for Italy so far), an
exam that is over. And `oversleeps`: when an exam begins in 75 to 20 minutes and his phone says that he is at
home and has not got up, he is rung out of bed, asked or not. A date with nothing but
the name of a course is its exam. **Spending** (`skills/spending.py`): what he says, and mails of his bank that
are clearly a payment with one single amount; the same amount said and mailed within two days is one payment. A plain payment, its
correction ("no, it was 4 euros") and the question for the sum never go to the model (`paid.py` reads them): it said "corrected" and had
corrected nothing.

**Plain questions about his day** (`skills/known.py`) never go to the model either: what is on today, tomorrow, on a weekday or this week, his
reminders, tasks, shopping list, exams, alarm, how long he slept, where he is, what he did today, what he has told in passing, and "cancel the
reminder". On 2 Jan "what's tomorrow" took six seconds and named a call that he had cancelled an hour before. Each is a sentence that asks for
this one thing and nothing else, written without Turkish letters; anything more goes to the model as before. Nothing is said that is not in a
drawer, and what cannot be read is said to be unknown. His own earlier orders no longer stand in `HIS LIFE`, only what came of them.

**When he comes back** (`skills/welcome.py`): `/status` has a line for the window once after 45 minutes away; told aloud only when he asks.

**Small deeds** (`words.py`). After a reminder, a thing for the shop, a task or a payment the answer is written in the code and goes out at
once, without asking the model again: quicker, in everyday words, and it can only say what was done. Only for a short message that asks for
one thing. `words.natural` takes "Certainly, sir." from the beginning and "Let me know if ..." from the end of what a small model writes.
`words.title` addresses him in one way in Turkish, whoever wrote the sentence: "sir", or "efendim" with `JARVIS_TITLE_TR=efendim`.

"I'm studying" keeps him quiet for two hours. A message about a break brings the cup of coffee onto the stage of the window
(`scene.Stage.told`), without a sound.

## Where he is (`home/`, `skills/where.py`)

The Home Assistant app on his phone sends its position and a few sensors to a Home Assistant on the server, which only passes them on.

```
phone app --https--> Tailscale Funnel --> tailscaled --> 127.0.0.1:8123 Home Assistant --> 127.0.0.1:8772/phone Jarvis
```

- **Lean**: `configuration.yaml` loads the web server, the page the app needs, `mobile_app` and one automation (250 MB instead of the usual
  half gigabyte and more). The version is pinned in `deploy.sh`.
- **How it is reached** (`http.json`): only from this machine, trusting only the proxy on it, and an address is shut out after five wrong
  passwords. It is written into Home Assistant's own store before the start, because what stands in the YAML is only tried for five minutes.
- **The wall** (`wall.sh`): its login page is on the internet, and Jarvis's API takes "trade kapat" from everybody on this machine. So Home
  Assistant runs as the user `jarvis-home`, and that user is refused on every port of Jarvis's except 8772, which knows only `/phone` and
  takes only numbers, times and a few known words. `deploy.sh home` tries it and stops everything when the wall does not hold.
- `deploy.sh home open` lets the phone in from outside, but only once his account exists: whoever comes first could make it.

`where.py` keeps the last position, when he was where (two weeks, no track), and when the screen was on (two days). A place is one he has
named: "this is home", "burası okul", or `name_this_place`. Arriving takes being within 120 m, leaving 240 m, so a jumping position does not
send him out. Three positions at the same spot outside the 120 m, after he has walked, count as leaving too: his supermarket is 190 m away.
His sleep is read from the long times in which neither phone nor laptop was used: the one with most hours between 23 and 10, together
with what belongs to it when he was up once in between ("7 h 41 min in all, up for 23 min at 07:58"). A look at the clock does not count,
one within an hour of the last use in the evening does (he was still awake), a lecture is no sleep, and coming home late is no getting up.
"I slept from two to
ten" (`i_slept`) goes before all that. What is known stands in every prompt (`NOW`), questions about it read `his_phone` ahead, and the
Today box of the
window shows it. The street is asked of OpenStreetMap, only when he asks where he is. "Don't follow my phone" stops it and deletes it.

A place is first remembered from one position, which can be a street off. Every position that comes while he has stayed there for twenty
minutes moves it towards where it really is (`_settle`; exact ones count more). And when he is back at a place within five minutes, he was
never away: his position had jumped. A position that leaps away faster than anybody walks, while the phone notices neither a step nor a
ride, is not believed for twenty minutes.

Only an alarm of a clock app is his alarm: Android names the next wake-up of any app, and on 1 Jan "your alarm at 01:06" was some app's own.
The steps are added up for each day, over a restart of the phone too.

**When he gets home** (`reminders.remind_at`): a reminder can hang on a place he has named instead of a time, for coming or leaving. Being
there already does not count. From then on it is a reminder like every other one, with the call when he has not seen it.

**At the shop** (`skills/shopping.py`): what he says he is out of goes on a list (`need_to_buy`), which stands in every prompt and in the Today
box. He is in a shop when he has stood within about 40 m of one for three minutes, a second position says so too, and he is not in a
vehicle; next to his own home only if he has just walked. Then he is written what is on the list, called after two minutes if he has not
looked and is still there, and asked once whether he got everything three minutes after he has left. Not more than once in 90 minutes.

The shops come from OpenStreetMap (Overpass), all supermarkets of a square of about 5 km at once, kept for a month. So no service is told
where in it he is or when he goes shopping, and nothing has to be asked while he stands there. Shops missing on the map are not noticed.

## Laptop (`laptop/`)

| file | what it does |
|---|---|
| `jarvis_app.py` | the main loop: wait for "hey jarvis", record, run a local command or ask the server, speak; starts the window |
| `echo.py` | takes the laptop's own music out of the microphone sound |
| `voice_id.py` | is it the owner who calls? The speaker model, his profile, learning it from the recording |
| `record_room.py` | records the owner's calls, in silence and over music |
| `record_sentences.py` | he reads twelve sentences and the wrongly written words are counted, for Gemini and, where its key may listen, for Scribe; `again` takes the same recordings once more, `gemini` goes back from Scribe |
| `activity.py` | which kind of program is in front and for how long, for the server's `skills/activity.py` |
| `talk.py` | what makes the window and WhatsApp one Jarvis: noting local commands, showing both conversations, files and pictures |
| `audio.py` | microphone stream, recording a command, the openWakeWord "hey jarvis" detector (loaded without its training libraries, which made start-up slow), playing answers |
| `server_link.py` | SSH tunnel to the server, `/ask`, cloud speech-to-text and text-to-speech |
| `speech_text.py` | text rules: misheard words, command patterns, cleaning an answer for speech |
| `common.py` | settings from `laptop.env` (`setting()`, the only place that reads the file), the log, the shared `STATE` the HUD draws |
| `bubble.py` | the short notice bubble at the top of the screen |
| `instance.py` | one Jarvis at a time; opening it again brings the running window back |
| `notices.py` | WhatsApp alerts (pushed by the server to `/notify`) slide in at the top in Jarvis's own bubble with a chime, also when the HUD is hidden, and stay in a small scrolling Notifications box under the JARVIS title |
| `jarvis_hud.py` | the full-screen HUD fed by `GET /status`: the cards, the figure and the words in the middle; or the small orb |
| `scene.py` | what is shown while he speaks, sentence by sentence: the figure, the card that lights up, the number, the words |
| `cards.py`, `charts.py` | the boxes: his day, exams, tasks, notifications; the two with lines, BingX and Market |
| `figures.py` | the fourteen things the points of light can form |
| `holo.py` | the points themselves, drawn by the graphics card into a picture that the HUD lays over its own |
| `backdrop.py` | the ground with its slow waves |
| `local_commands.py` | Spotify, YouTube, apps, volume, "wake up" — English and Turkish; `music_on()` tells the main loop that a song can be heard: then there is no window in which he can go on without "hey jarvis", or the song would be taken for him |
| `pc_remote.py` | token-protected API the server uses (reverse SSH tunnel) for WhatsApp PC control, the screenshot, a click and typed words |
| `browser.py` | the browser by voice: tabs, scrolling, going back, a search; clicks and types for the server, but never where money moves |
| `browser_words.py` | what he can say to the browser |
| `wake_model.py` | the detector for "hey jarvis": loading it, having it on disk |
| `hands.py` | one step of a job in the browser and the picture of the page after it; "stop" |
| `youtube.py` | the newest video of a channel, asked from YouTube itself |
| `desk.py` | the Windows functions for that: windows, keys, the mouse |

**The scene in the window.** Nobody plans it: `audio.say()` tells which sentence is being said, since when and for how long
(`STATE["caption"]`), and `scene.about()` looks at each sentence by itself. The numbers in it come from `/status`, not from the
sentence, and when it is not clear which exam is meant there is none. An answer that is not spoken is shown after a moment. An urgent
alert turns the middle amber until he speaks. While he waits for an answer the ball draws together into a small net of nerves with
light running along its threads. What was said has no box of its own any more, it stands under the figure. Only what moves is painted
for each frame; if that takes more than 12 ms on his laptop, fewer frames are drawn, and `voice.log` says how many ("screen: ...").
When nothing happens, or he works in another window, it is slower too. Without a graphics card, or once after a start that did not
survive it (`figure_trial`), the old orb is drawn.

Values that change while the app runs (the microphone stream, the wake-word model, the tunnel) live in one module
and are always reached through it (`audio.stream`, `server_link.tunnel`); a test checks that.

## Settings and secrets

| where | what |
|---|---|
| server `jarvis-data/.env` | Gemini key, owner name, city, time zone, bill reminder, address of the outside watcher |
| server `secrets/` | BingX (read-only), ElevenLabs, Tavily keys, the PC token |
| server `secrets/telegram.json` | Telegram login and the chosen groups, made by `telegram_login.py` |
| server `wa/config.env` | owner and bot numbers (the bridge and the calls) |
| server `/var/lib/jarvis-home` | Home Assistant's settings and his account there, made by `deploy.sh home` |
| server `wa-call/session.db` | the WhatsApp login of the calls, made by `deploy.sh call` |
| laptop `jarvis-data/laptop.env` | server address, Spotify / YouTube / Google client ids |

None of these are in the repository.
