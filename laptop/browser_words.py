"""What he can say to the browser: the words browser.py goes by, English and Turkish. A whole sentence must fit (fullmatch), so that a
sentence about something else is never taken for a command."""
import re

NTH = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "last": 9, "one": 1, "two": 2,
        "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "ilk": 1, "birinci": 1, "ikinci": 2, "üçüncü": 3,
        "dördüncü": 4, "beşinci": 5, "altıncı": 6, "yedinci": 7, "sekizinci": 8, "son": 9}
_N = r"(?:(?P<n%d>\d)\.?(?:st|nd|rd|th)?|(?P<w%d>" + "|".join(NTH) + "))"
_GO, _GEC = r"(?:go (?:back )?to |switch to |open |show )?(?:the |my )?", r"(?:(?:y[ei])? ?(?:ge[çc]|git|d[öo]n|a[çc]|g[öo]ster)\w*)?"
_LITTLE = r"(?: (?:just )?a (?:little|bit)(?: bit)?(?: more)?)"
SAID = [(name, re.compile(rx, re.I)) for name, rx in (
    ("new tab", r"(?:open )?(?:a |an )?(?:new|empty) tab|yeni (?:bir )?sekme(?: a[çc]\w*)?"),
    ("reopen", r"(?:re-?open|open|bring back|restore) (?:the |that |my )?(?:last )?closed tab(?: again)?|"
               r"re-?open (?:the |that )?(?:last )?tab|"
               r"(?:son )?(?:kapanan|kapatt[ıi][ğg][ıi]m) sekmeyi (?:geri )?(?:a[çc]|getir)\w*"),
    ("close tab", r"close (?:the |this |that |my |current )*tab|(?:bu |[şs]u )?sekmeyi kapat\w*"),
    ("next tab", _GO + r"next tab|(?:switch|change)(?: the)? tabs?|(?:bir )?(?:sonraki|di[ğg]er|[öo]b[üu]r|yandaki) sekme" + _GEC +
     r"|sekme(?:yi)? de[ğg]i[şs]tir\w*"),
    ("previous tab", _GO + r"previous tab|(?:bir )?[öo]nceki sekme" + _GEC),
    ("tab", _GO + _N % (1, 1) + r" tab|" + _GO + r"tab (?:number )?" + _N % (2, 2) + "|" + _N % (3, 3) + r" sekme" + _GEC),
    ("go back", r"go back|(?:bir )?geri (?:d[öo]n|git)\w*"),
    ("back", r"go back (?:a|one|to the (?:previous|last)) page|(?:the )?previous page|"
             r"(?:bir )?[öo]nceki sayfa(?:ya)?(?: d[öo]n\w*| git\w*)?"),
    ("forward", r"go forward|(?:bir )?ileri git\w*"),
    ("refresh", r"(?:refresh|reload)(?: the| this)?(?: page| tab)?|(?:sayfay[ıi] )?yenile\w*"),
    ("a little down", r"scroll(?: down)?" + _LITTLE + r"(?: down)?|bira?z a[şs]a[ğg][ıi](?:ya)?(?: in\w*| kay\w*)?|"
                      r"a[şs]a[ğg][ıi](?:ya)? bira?z (?:in|kay)\w*"),
    ("a little up", r"scroll up" + _LITTLE + r"|scroll" + _LITTLE + r" up|bira?z yukar[ıi](?:ya)?(?: [çc][ıi]k\w*| kay\w*)?|"
                    r"yukar[ıi](?:ya)? bira?z (?:[çc][ıi]k|kay)\w*"),
    ("bottom", r"(?:scroll|go)(?: down)?(?: all the way)?(?: down)? to the (?:bottom|end)(?: of the page)?|scroll all the way down|"
               r"(?:sayfan[ıi]n )?(?:en alta?|en alt[ıi]na|sonuna|sona) (?:in|git|kay)\w*"),
    ("top", r"(?:scroll|go)(?: back)?(?: up)?(?: all the way)?(?: up)? to the (?:top|beginning)(?: of the page)?|scroll all the way up|"
            r"(?:sayfan[ıi]n )?(?:en [üu]ste?|en [üu]st[üu]ne|en ba[şs]a|ba[şs][ıi]na) (?:[çc][ıi]k|git|d[öo]n|kay)\w*"),
    ("down", r"scroll(?: down)?(?: more| again| the page)?|page down|(?:sayfay[ıi] )?a[şs]a[ğg][ıi](?:ya)? (?:in|kay)\w*"),
    ("up", r"scroll up(?: more| again)?|page up|(?:sayfay[ıi] )?yukar[ıi](?:ya)? (?:[çc][ıi]k|kay)\w*"),
    ("zoom reset", r"(?:reset|normal)(?: the)? zoom|zoom (?:back )?to normal|normal boyut\w*(?: d[öo]n\w*| getir\w*)?"),
    ("zoom in", r"zoom in(?: more|" + _LITTLE + r")?|(?:sayfay[ıi] )?(?:yak[ıi]nla[şs]t[ıi]r|b[üu]y[üu]t)\w*"),
    ("zoom out", r"zoom out(?: more|" + _LITTLE + r")?|(?:sayfay[ıi] )?(?:uzakla[şs]t[ıi]r|k[üu][çc][üu]lt)\w*"),
    ("leave full screen", r"(?:exit|leave|close|quit|stop|end|cancel|(?:get|go|come|take (?:it|me|this)|turn|switch|put it|bring (?:it|me))"
                          r"(?: back)? ?(?:off|out))(?: of| from| in| off)?(?: the| this)? full ?-?screen(?: mode)?|"
                          r"(?:turn|switch) (?:the )?full ?-?screen(?: mode)? off|(?:make it |back to )(?:the )?normal(?: size| screen)?|"
                          r"tam ekran(?:dan|[ıi])? (?:[çc][ıi]k|kapat|kald[ıi]r|k[üu][çc][üu]lt)\w*"),
    ("full screen", r"(?:go |go to |make (?:it|this|the (?:video|page)) |open (?:it |the video )?(?:in )?)?"
                    r"(?:the )?full ?-?screen(?: mode)?|(?:videoyu )?tam ekran(?: yap\w*| ol\w*)?"),
    ("pause video", r"(?:pause|stop)(?: playing)? (?:the |this |that )?(?:youtube )?video|(?:bu |[şs]u )?videoyu (?:durdur|duraklat)\w*"),
    ("resume video", r"(?:resume|continue|unpause)(?: playing)? (?:the |this |that )?(?:youtube )?video|"
                     r"(?:bu |[şs]u )?video(?:yu|ya) devam (?:et|ettir)\w*"),
    ("enter", r"(?:press|hit) (?:the )?enter(?: key)?|enter[' ]?(?:a|tu[şs]una)? bas\w*"),
    ("escape", r"(?:press|hit) (?:the )?esc(?:ape)?(?: key)?|esc[' ]?(?:ye|e|tu[şs]una)? bas\w*"),
    ("google", r"(?:google|search for|search|look for|look up) (?P<q1>.+?) (?:on|in|with) google|(?:search (?:on |in )?google for|"
               r"google for) (?P<q2>.+)|google'?da (?P<q3>.+?) ara(?:t\w*|r m[ıi]s[ıi]n)?|(?P<q4>.+?)(?:'[yn]?[ıiuü])? google'?da ara\w*"),
    ("site", r"(?:open|go to|visit) (?P<u1>[\w-]+(?:(?:\.| dot | nokta )[\w-]+)+(?:/\S*)?)|"
             r"(?P<u2>[\w-]+(?:(?:\.| dot | nokta )[\w-]+)+(?:/\S*)??)(?:'\w{1,3})? (?:a[çc]|gir)\w*"),
    ("again", r"(?:scroll )?(?:more|again)|once more|one more time|bir(?: kere)? daha|bi daha|bira?z daha"),
)]
# "write Travis Scott in the search bar" on these pages is done with the page's own address, at once and without looking for the box
SEARCHES = [(re.compile(rx, re.I), name, url) for rx, name, url in (
    (r"\byoutube\b", "YouTube", "https://www.youtube.com/results?search_query="), (r"\bamazon\b", "Amazon", "https://www.amazon.it/s?k="),
    (r"\bwikipedia\b", "Wikipedia", "https://en.wikipedia.org/w/index.php?search="), (r"\breddit\b", "Reddit", "https://www.reddit.com/search/?q="),
    (r"\bgithub\b", "GitHub", "https://github.com/search?q="), (r"(?:^|/ )X\b(?= - )|\btwitter\b", "X", "https://x.com/search?q="),
    (r"\bgoogle\b", "Google", "https://www.google.com/search?q="))]
_BOX = r"(?:the |this )?(?:youtube |google )?search (?:bar|box|field|area)"
IN_THE_BOX = re.compile(r"(?:type|write|enter|put|search(?: for)?) (?P<a>.+?) (?:in|into|on|to) " + _BOX +
                        r"(?: and (?:then )?(?:search|press enter|hit enter|enter|go)(?: it)?)?|"
                        r"arama (?:kutusuna|[çc]ubu[ğg]una|yerine|k[ıi]sm[ıi]na) (?P<b>.+?) yaz\w*(?: ve (?:ara|enter\S* bas)\w*)?", re.I)
SEARCH = re.compile(r"search(?: for)? (?P<a>.+)|(?P<b>.+?)(?:'[yn]?[ıiuü])? ara(?:t|r m[ıi]s[ıi]n)?", re.I)
A_QUESTION = re.compile(r"\b(?:news|latest|about|price|weather|who|what|why|how|when|web|internet\w*|haber\w*|fiyat\w*|hava|"
                        r"hakk[ıi]nda|kim|ne|bir?|ben[ia]|biz[ie]|onu|bunu|[şs]unu|annem\w*|babam\w*|karde[şs]\w*|numara\w*)\b", re.I)
FILES = re.compile(r"\.(?:pdf|docx?|xlsx?|pptx?|txt|csv|py|png|jpe?g|gif|mp[34]|zip|exe)$", re.I)
BEFORE = re.compile(r"^(?:\W|\b(?:hey|ok|okay|now|and|then|please|jarvis|can you|could you|would you|l[üu]tfen|[şs]imdi|hadi|tamam|bana|"
                     r"kanka)\b)+", re.I)
AFTER = re.compile(r"(?:[^\w/]|\b(?:please|jarvis|now|sir|for me|l[üu]tfen|kanka|m[ıi]s[ıi]n|bakal[ıi]m)\b)+$", re.I)
# "open the second video" means one on the screen: the server has to look for it (without this YouTube looked for a video of that name)
ON_SCREEN = re.compile(
    r"^open (?:the |that |this )?(?:(?:\d+(?:st|nd|rd|th)?|top|next|last|first|second|third|fourth|fifth|sixth|seventh|eighth) )?"
    r"(?:one|video|result|link|e?-?mail|message|picture|image|photo|post|item|product|article|comment|chat|file|slide|story)s?"
    r"(?=$| (?:on|in|from|at|with|about|called|named|by)\b)|"
    r"^(?:(?:en [üu]stteki|\d+\.?|ilk|birinci|ikinci|[üu][çc][üu]nc[üu]|d[öo]rd[üu]nc[üu]|be[şs]inci|alt[ıi]nc[ıi]|son|"
    r"s[ıi]radaki|[şs]u|bu)(?: [cç][ıi]kan)? )(?:video|sonu[çc]|link|mail|mesaj|resim|resm|foto|haber|g[öo]nderi|[üu]r[üu]n|"
    r"yaz[ıi]|sohbet|dosya|slayt|hikaye)\w* a[çc]\w*$",
    re.I)
