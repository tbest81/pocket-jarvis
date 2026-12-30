# Copy trading

A trader posts a trade in a Telegram topic or channel; Jarvis reads the post, opens the same trade on the owner's BingX account in the
owner's size, follows it and closes it when the trader does. This page says how the code decides, what it refuses, and what happens when
something fails.

| file (in `server/jarvis/skills/`) | what it does |
|---|---|
| `telegram_watch.py` | reads the chosen chats, only reads; hands each post to `copytrade.auto()` in order |
| `copytrade.py` | what the post says, which trade it is about, how big the owner's trade should be, what he is told |
| `autotrade.py` | the only code that can send an order: checks, entry, stop, closing, and what is left after a failure |
| `bingx.py` | reading the account, with a key that cannot trade |
| `trader_words.py` | passes on what the traders write besides trades, as information; it decides nothing |

The model has **no order tool**. It reads a post and copies numbers from it; everything that is computed or decided is code. The trading key
can trade futures, cannot withdraw and works only from the server.

## From a post to an order

1. **The post arrives.** An album is one post; a forwarded post belongs to the one who wrote it, not to the one who passes it on. Only the
   traders in `JARVIS_TRADERS` count (`_who`): the X link in the text, else the name on the card, else who wrote it. A name without a picture
   is no card, and what the first trader writes about the second one, or beside a stranger's link, is not his.
2. **It is read** by the strong models (others when their quota is used up, the connection breaks or the answer is none), which are told who
   wrote it and what is open, so that "stopped out" without a coin is understood. A card whose own percentage does not follow from its entry,
   price and leverage is read again by another model.
3. **The words are checked in code** (`_by_the_words`, `_only_talk`), because they say some things more surely than a model: a post without
   a card is a new trade only when it says long or short *and* that it is opened now; "I close the remaining 30%" closes everything; one
   closed and one open card of the same coin close nothing; a price that is in neither the text nor on a card is dropped; an order that
   only waits ("limit short at 480") is no trade until it is filled. In an answer to an older post only the new words count.
   **Words only ever hold an order back, and only what he has done counts**: "I will close the rest at 95" or "not closed yet" closes
   nothing. A coin that he typed is meant as it stands ("TOON" is not TON); only a name read from a picture may lack a letter.
4. **The side must be sure**: the word in the text, the sign of the profit and the side of the stop must agree with it, otherwise a
   different model must see the same side. If not, the trade is only reported.
5. **Which trade is it?** (`_one` in `copytrade.py`) A close, a part close, news of a trade that is known (`_he_goes_on`: an addition, a
   second entry, a cut seen on the card), or a new one (`_he_opened`). See "One trade in two chats". What was first said more than 12
   hours ago, and the card of a trade that is over, is offered with the command and not opened. A close comes before a new trade of the
   same post. A close that fits none of his copies and may still be one is told.
6. **The plan** (`_plan`): the trader's leverage, cross margin, his stop (without one: twice the price for a short, half of it for a
   long), his target, and the size below.
7. **It is written down** (`begin`) before the post counts as done, so that a restart cannot lose it silently.
8. **The order** (`_open`): a post-only limit order with the stop attached; not filled after two minutes, it is cancelled and a market
   order follows if the price is still near. The position is then read back: too large, and the rest is closed; no stop, and one is
   placed, or the position is closed. A refusal that may be none ("busy", "internal error") is believed only after the order was looked for.

**Size.** `trade liq 10` (default): every trade is 1/9 of the balance, so that alone it is liquidated only at ten times the price, with room for
one addition. `trade birebir`: the trader's share of his own account. `trade pay 5`: as much as costs 5% at the stop. A share he writes himself
("opened with 1/8 of my balance") beats all three.

**Whose trades.** `trade takip` chooses. The others are only reported, with the command that lets Jarvis in (`trade gir COIN`, for 24
hours). A post of one trader never touches the copy of another.

### What refuses an order

All reasons stand in one table, `_gate()`. The same table answers before the owner is told to write a command (`why_not`), so he is never
offered one that would then be refused.

- the card was not read completely, or the side is not sure; no stop, or the price has passed it
- the price is more than 3% from the trader's entry
- BingX lets no bot trade the contract, or the order would be below its minimum
- the coin is held already: by hand, for another trader, in the other direction (one-way mode), or while an older copy is being closed
- three entries in one coin; all cross positions together above three times the balance
- the trader has closed the trade meanwhile, or the owner has written `trade kapat`

## While a copy is open

Additions (under the stop of the trade), part closes (the same share, rounded down; 95% or more closes everything) and closes are carried
out. **A stop or target the trader moves later is not**: every post about an open copy that led to nothing is told with his words and the
command for getting out. Edited, deleted, spoken and unreadable posts are told too, never acted on.

A close is written down as `closing` before it is tried and is repeated until BingX shows that the position is gone. Every 30 seconds the
copies are compared with BingX: one that its stop, its target or the owner closed is forgotten, a missing or too small stop is reported.
A part close that BingX refuses is repeated too, and never done twice. A close that comes while the entry is still on its way ends the
entry and closes what was filled. Orders that a closed copy leaves behind and that cannot be taken back at once (`untidy`) are tried again,
because such a stop would close the owner's own next position.
Right after a part close a second stop that closes whatever is there is put beside the first one, which is too large by then.

Each new trade comes as a card (what the stop and the target would bring, worked out in code) and, from a thread of its own, one or two
sentences by a model; a sentence with a number or a claim of an order in it is replaced by one made in code.

A position the owner opened himself is never touched, and Jarvis's copy stops being followed the moment it is gone: what he opens later in
that coin is his. A second position with isolated margin in the same coin (a BingX voucher opens such a one) is not the copy either.

## What they write besides trades

A post of a trader in which no trade was read, and about which the owner was told nothing else, reaches him with its words
(`trader_words.py`, messages with 💬). It is handed over after everything about trades is done, put in a file, and sent by a thread of its
own, so it can neither hold up nor break the reader. The same words from a second chat come once, what is written between midnight and
eight waits for the morning. `trade mesaj kapat` and `trade mesaj aç` switch it; the words about it are looked at before every other trade
command, because a sentence that ends with "kapat" is otherwise about closing trades.

## One trade in two chats

A trader may post the same trade in his channel and in the group, hours apart and with the numbers of two accounts, and the next trade in the
coin can begin before the other chat has told the end of the last one. Within one chat the posts come in order, so every trade remembers
which chats have told it (`in`), its last change (`told`), each cut (`cuts`), its end (`ended`) and every entry it has shown (`entry`, `at`,
`was`). From that follows: a close in a chat that has not told the newer trade yet belongs to the older one (`_older_one`); a card of the other
account is no addition (`_catching_up`); a trade that is over is not opened by its late card (`_over`), and that card says nothing about a newer
trade that is open. A trade told in words has no known entry: its card may follow, also after an addition, but a card opened at the price of
now, more than 5% away, is a new one.

When the numbers contradict each other the rule is the same everywhere: a possible second entry is offered with the command and not made
(`_shown_before`), because in a trade that is over nobody would close it. One case cannot be decided: a close told only in the chat that never
told the trade, while the trade before it ended within a day. Nothing is closed then, and the owner gets the command for it.

## Commands

`trade durum` shows everything, `trade yardım` lists the rest. Typed commands work the same on WhatsApp and on the laptop. One that is not
written exactly is answered in code and does nothing; it never reaches the model. `trade kapat` also calls off an entry that is still on its
way; `trade canlı` names copies whose trader closed while Jarvis was switched off. When a coin has two trades the full command is
shown (`trade gir COIN short`, `trade kapat COIN long`). A name or a word in front ("Jarvis, trade dur", "hemen trade kapat COIN") changes nothing.

A **spoken** command can be misheard: `spoken.py` says back what it would do ("close HOME short, now about -2.59 dollars. Yes or no?"), and only a
plain yes as the very next message, within two minutes and in the same place, carries it out. Coins and commands are in no dictionary, so
a recording that mentions a trade is transcribed once more with their names in the prompt.

`telegram_login.py ekle` adds a chat; for a channel it also stores whose it is, because the posts there do not say so.

`trade günlük` shows the last posts: what was read in each and what was decided. `trade kontrol` runs the whole chain once with a small real
trade from a made-up post. A restart in the middle of it (`check_cut_off`) closes what it had opened, because no trader ever would, and says so.
`deploy.sh switch` waits for a running order or check, 5 minutes at most.

## When something fails

| what | what happens |
|---|---|
| Gemini or BingX is down when a post comes | tried again for 20 minutes, then he gets the post's words |
| the connection to Google breaks, or half an answer comes | the next model is asked; only what Google itself refuses is a wrong request |
| Telegram does not answer | a fresh connection after 90 seconds |
| one post cannot be fetched or prepared | tried for 20 minutes, then he is told and the next ones are read |
| BingX does not answer before the order | asked again, then the job is repeated after 5, 20 and 60 seconds at the price of then |
| the answer to an order is lost | looked up by its `clientOrderId`, never sent again; until it is clear the entry stays `pending` |
| the process ends in the middle of an entry | the waiting order is cancelled; what was filled gets its stop checked and is followed |
| it ends between the decision and the order | he is told; nothing is sent late |
| a close fails (outage, market shut) | repeated until the position is gone |
| the disk is full | closes and commands are still carried out, and the self-check says so |
| BingX shows no positions for a moment | believed only when the stop is gone too, or after minutes |
| Many positions, all looked at in the same second | every address of BingX is asked at most half as often as it allows (`bingx.wait_turn`): one question too many and BingX shuts it for 5 minutes |
| BingX refuses the account for asking too often all the same | nothing is asked until it answers again, orders wait and are measured anew |
| the server was down for more than 20 minutes | closes are still carried out, new trades only told |
| the trading key is no longer taken, the reader is silent, a chat is lost, a data file is damaged | the self-check or the reader tells him |
| the whole server is down, or WhatsApp takes no messages for 10 minutes | an outside watcher mails him; the stops are orders on BingX and stay |

BingX counts the questions of the whole account. The screen and the answer to "what are my trades" therefore use what the watcher read last
(a missing stop is always looked up again), and the position mode is asked at most once a minute.

### Known limits

- Several entries at the same moment can together pass the limit of three times the balance (only with `trade birebir`; the default size is far
  below it).
- When the words come first and the card follows more than half an hour later with a clearly different entry, that counts as a second entry
  (within the limits above).
- A new topic in a group is not read until it is chosen, and an edit is only noticed for posts in which something was read.
- Messages that wait in the WhatsApp bridge while WhatsApp is disconnected are lost when the bridge itself restarts.

## How it is tested

- `test_autotrade.py`: a fake BingX that refuses what the real one's documentation forbids (side and position side, prices with an order
  type, closing more than there is, the shape of a `clientOrderId`, a number with more decimals than the contract allows), and every
  kind of contract is opened, halved and closed on it.
- `test_which_trade.py`: every rule that says which trade a post is about, by itself, with its limits.
- `test_his_words.py`: sentences as traders write them, from the post to the order on the fake exchange.
- `test_telegram_watch.py` and `test_llm_limits.py` run the real libraries as well: Telethon's own messages and answers, and Google's library
  against a server that hangs up in the middle.
- `test_two_chats.py`: a made-up trader whose real positions are known, half of everything told twice.
- `test_faults.py`: calls fail at random and the process ends anywhere; after ten calm minutes no order may be left waiting, no position
  unwatched, without a stop or larger than planned.
- `test_whole_chain.py`: posts, reader, decision, orders and exchange together, with failures at any call and at every write to disk.
- `test_his_commands.py`: every command Jarvis suggests is written back to it, and must do what was said.
- `server/trader_history.py` (run by hand) holds the code against real old posts and measures how the traders did. Research only.

The reading of the pictures by the model is not covered by these tests. It was measured once on 61 real cards of the followed trader: side, coin and
leverage right on all, two of 122 prices wrong by a thousands comma, which the code now corrects.
