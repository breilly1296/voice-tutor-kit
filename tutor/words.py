"""The words of the study materials as search compares them: what counts as one word, the forms and spellings it can have,
the numbered parts of a text ("chapter 4", "Canto VII"), and what taking a page's text out of its file does to all of these.

Nothing here knows about files or indexes; search.py does.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Container

# ---------------------------------------------------------------------------
# One word
# ---------------------------------------------------------------------------

# Chinese and Japanese don't put spaces between words: there each character counts as a word.
_CJK = "\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff"
_RAISED = "\u00b2\u00b3\u00b9\u2070-\u209c"  # small raised figures: a footnote's mark isn't part of the word before it
# Accents, points and vowel signs that are characters of their own: Hebrew, Arabic and Hindi have them inside a word. (Not
# those of Thai and the scripts after it, which put no spaces between words: there they part what can be found by itself.)
MARKS = "".join(c for c in map(chr, range(0x300, 0xe00)) if unicodedata.category(c)[0] == "M")
# A number with its separators (1,250,000.50), one with points in it (4.2, 48.25), or a run of letters and digits.
WORD = re.compile(rf"\d{{1,3}}(?:[,'’\u2009\u202f]\d{{3}})+(?:\.\d+)?(?!\d)|\d+(?:\.\d+)+"
                  rf"|(?:[^\W_{_CJK}{_RAISED}]+[{MARKS}]*)+|[{_CJK}]")
_ASCII_WORD = re.compile(r"\d{1,3}(?:[,']\d{3})+(?:\.\d+)?(?!\d)|\d+(?:\.\d+)+|[A-Za-z0-9]+")  # the same, and twice as fast
_SEPARATORS = str.maketrans("", "", ",'’\u2009\u202f")
_LETTERS = str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "þ": "th", "ð": "d", "ł": "l", "đ": "d", "ı": "i"})
_FRACTIONS = "¼-¾⅐-⅞"
_FIGURE = re.compile(f"[{_RAISED}{_FRACTIONS}]")
_LOWERED = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
# Raised figures are a power where they stand on something short ("x²", "10⁻³"); on other words they are a footnote's mark.
_POWER = re.compile(rf"(?<![^\W_])(?<!\d[,.'’])([^\W_{_RAISED}]{{1,3}})([²³¹⁰-ⁿ]+)")

# Words that say little about what is being looked for, and those people wrap a question in ("where does it say..."). They
# only count where a query has nothing else, and in lining a quotation up with a page.
SMALL = frozenset(
    "a an the and or but nor so yet if then than as of in on at to for from by with into onto upon out up down off over "
    "under about after before between through during without within against is are was were be been being am do does did "
    "done doing have has had having will would shall should can could may might must not no it its this that these those "
    "there here he she they him his her them their we us our you your i me my who whom whose which what when where why how "
    "all any each every some such own same other another both either neither few more most much many very just only also "
    "too even still again ever never now s t d ll re ve don doesn didn isn aren wasn weren won wouldn couldn shouldn um uh "
    "ok okay yes please like well really actually basically thing things something anything say says said tell talk talks "
    "talking explain show find look know think want need get got go going gonna let bit part stuff somewhere page "
    "pages".split())


def in_line(text: str) -> str:
    """A text with the small figures of its formulas and fractions as people type them: "CO2" for "CO₂", "x^2" for "x²",
    "5 1/2" for "5½"."""
    if text.isascii() or not _FIGURE.search(text):
        return text
    text = re.sub(f"[{_FRACTIONS}]", lambda m: f" {unicodedata.normalize('NFKC', m[0]).replace('⁄', '/')}", text)
    return _POWER.sub(lambda m: f"{m[1]}^{unicodedata.normalize('NFKC', m[2])}", text.translate(_LOWERED))


def split(text: str) -> list[str]:
    """The words of a text as they are written, in order."""
    return (_ASCII_WORD if text.isascii() else WORD).findall(in_line(text))


def fold(word: str) -> str:
    """A word as search compares it: without capitals, accents, joined letters or the separators in a number, so that
    "Thorshofn" finds "Þórshöfn" and "1250" finds "1,250.00"."""
    if word.isascii():
        word = word.lower()
    else:
        word = unicodedata.normalize("NFD", unicodedata.normalize("NFKC", word).casefold().translate(_LETTERS))
        word = "".join(c for c in word if not unicodedata.combining(c))
    if word[:1].isdigit():
        word = word.translate(_SEPARATORS).removesuffix(".00")
    return word


def also(word: str) -> list[str]:
    """What else a word with digits in it is to be found as. An ID that ran into the next word ("1044Q5") is both of
    them; an ID is said without the zeros in front of it; "12.500" is how much of Europe writes 12,500; "ch01" is
    chapter 1."""
    out = []
    pieces = re.split(r"(?<=\d)(?=[^\W\d_])", word)
    for piece in pieces:
        if len(pieces) > 1:
            out.append(piece)
        if re.fullmatch(r"0+[1-9][\d.]*", piece):
            out.append(piece.lstrip("0"))
        elif re.fullmatch(r"[1-9]\d{0,2}(?:\.\d{3})+", piece):
            out.append(piece.replace(".", ""))
        named = re.fullmatch(r"([^\W\d_]+)(\d{1,4})", piece)
        if named and named[1] in _KINDS and int(named[2]):
            out.append(f"{_KINDS[named[1]]}#{int(named[2])}")
    return out


# ---------------------------------------------------------------------------
# Numbered parts: "chapter 4", "Canto VII", "problem no. 12"
# ---------------------------------------------------------------------------

# What a text calls its numbered parts, with short forms and other languages' words. Each part counts as one word of its
# own ("chapter#4"), because its two halves say little: "canto" and "7" are on most pages of a poem.
_KINDS = {fold(name): kind for kind, names in {
    "chapter": "chapter chapters ch chap chaps kapitel chapitre capítulo capitolo глава главы κεφάλαιο",
    "canto": "canto cantos", "part": "part parts pt teil partie parte часть μέρος", "book": "book books bk",
    "unit": "unit units", "module": "module modules mod", "section": "section sections sec sect", "volume": "volume vol",
    "act": "act acts", "scene": "scene scenes", "lesson": "lesson lessons", "lecture": "lecture lectures lec",
    "week": "week weeks wk", "stage": "stage stages", "step": "step steps", "case": "case cases", "rule": "rule rules",
    "article": "article articles art", "sonnet": "sonnet sonnets", "psalm": "psalm psalms", "slide": "slide slides",
    "problem": "problem problems prob", "question": "question questions q", "exercise": "exercise exercises ex",
    "example": "example examples", "exhibit": "exhibit exhibits", "table": "table tables", "figure": "figure figures fig",
    "theorem": "theorem theorems", "equation": "equation equations eq", "appendix": "appendix appendices",
}.items() for name in names.split()}
# What the numbers of a file are, where nothing but the number stands there ("12. What is..."), if its name or a heading has
# one of these words; and what people call one of them.
ASKING = frozenset("question questions problem problems exercise exercises quiz quizzes drill drills homework assignment "
                   "assignments exam exams test tests mcq mcqs answer answers solution solutions".split())
ASKED = ("question", "problem", "exercise")
# What the parts are called that only ask about what a chapter has explained, or say it again in short: "Exercise Set A",
# "Review questions", "Key Terms"; and the words that ask for one of them.
ASIDE = re.compile(r"(?:chapter|end|of|review|discussion|practice|self|study|test|additional|[\W\d]){0,12}"
                   r"(?:questions|exercises|problems|(?:exercise|problem)(?= sets?\b)|solutions?(?= (?:to|key|manual)\b)|"
                   r"multiple.choice|quiz|quizzes|answers?|homework|thought.provokers|"
                   r"key (?:terms|points|words)|glossary|summary|recap|review|index)\b"
                   r"(?:\W*(?:sets?|key|and|to|for|of chapter)\b.*)?\W*", re.IGNORECASE)
ASIDES = ASKING | frozenset("practice review summary recap glossary terms definition definitions index".split())
_HEADED = {"exercise": ("e", "ex"), "problem": ("p", "pr"), "question": ("q",)}  # with a number of two parts: "E4-13"
_NUMBERED = re.compile(r"^[ \t]*(?:\(?(\d{1,3}) ?[.)](?=\s)|\|[ \t]*(\d{1,3})[ \t]*\|)", re.MULTILINE)
# Parts that go on until the next of their kind begins: page 130 is in chapter 4 whether or not it says so.
HOLDING = frozenset("chapter canto part book unit volume module act scene lesson lecture week stage".split())
PAGE_WORDS = frozenset(("page", "pages", "p", "pp", "pg", "printed"))

_UNITS = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
          "eighteen nineteen")
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety"
_NUMBERS = {w: n for n, w in enumerate(_UNITS.split(), 1)} | {w: 10 * n for n, w in enumerate(_TENS.split(), 2)}
_LARGE = {"hundred": 100, "thousand": 1000, "million": 1_000_000}
_SIGNS = frozenset(("dollar", "dollars", "euro", "euros", "pound", "pounds", "percent"))
_ORDINALS = {fold(w): n for names in (
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth "
    "sixteenth seventeenth eighteenth nineteenth twentieth",
    "primo secondo terzo quarto quinto sesto settimo ottavo nono decimo",
    "premier deuxième troisième quatrième cinquième sixième septième huitième neuvième dixième",
    "первая вторая третья четвёртая пятая шестая седьмая восьмая девятая десятая",
    "πρώτο δεύτερο τρίτο τέταρτο πέμπτο έκτο έβδομο όγδοο ένατο δέκατο") for n, w in enumerate(names.split(), 1)}
_ROMAN = re.compile(r"(?=[ivxlc])(c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})")
_ROMAN_VALUES = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}


def roman(word: str) -> int:
    """The value of a Roman numeral up to 399; 0 for anything else."""
    if not word or not _ROMAN.fullmatch(word):
        return 0
    values = [_ROMAN_VALUES[c] for c in word]
    return sum(-v if v < after else v for v, after in zip(values, values[1:] + [0]))


def number_at(words: list[str], i: int) -> tuple[int, int]:
    """The number that starts at this place, in digits, words ("forty thousand") or Roman numerals, and the place after
    it; (0, i) if there is none."""
    word = words[i] if i < len(words) else ""
    if word.isdecimal() and len(word) <= 4:
        return int(word), i + 1
    if word not in _NUMBERS:
        n = roman(word)
        return (n, i + 1) if n else (0, i)
    total = part = 0
    while i < len(words):
        n = _NUMBERS.get(words[i], 0)
        if n and (part % 100 == 0 or (part % 100 >= 20 and part % 10 == 0 and n < 10)):  # "twenty one", but not "one two"
            part += n
        elif words[i] == "hundred" and part:
            part *= 100
        elif words[i] in _LARGE and part:
            total, part = total + part * _LARGE[words[i]], 0
        elif not (words[i] == "and" and i + 1 < len(words) and words[i + 1] in _NUMBERS and (part or total)):
            break
        i += 1
    return total + part, i


def is_sign(words: list[str], i: int) -> bool:
    """Whether a word is what people say for the sign at a number: "ninety dollars" is $90 on the page."""
    before = words[i - 1] if i else ""
    return words[i] in _SIGNS and (before[:1].isdecimal() or before in _NUMBERS or before in _LARGE)


# A small number stands in a text in digits or as a word ("one" is seldom a number, "1st" is the first), and a month often in
# short: "Dec. 31".
OTHER_WAY = {w: [str(n)] for w, n in _NUMBERS.items() if n > 1} | {str(n): [w] for w, n in _NUMBERS.items() if n > 1}
for _ways in ("january jan", "february feb", "march mar", "april apr", "june jun", "july jul", "august aug", "september sept sep",
              "october oct", "november nov", "december dec", "first 1st", "second 2nd", "third 3rd", "fourth 4th", "fifth 5th"):
    OTHER_WAY |= {w: [other for other in _ways.split() if other != w] for w in _ways.split()}


def _in_two(words: list[str], i: int) -> tuple[str, str, int] | None:
    """A number of two parts that starts at this place, "4.13", or "4-13", which is two words: (4, 13, the place after)."""
    first, *more = words[i].split(".") if i < len(words) else [""]
    if first.isdecimal() and len(more) == 1:
        return first, more[0], i + 1
    if first.isdecimal() and not more and words[i + 1:] and re.fullmatch(r"\d{1,3}[a-z]?", words[i + 1]):
        return first, words[i + 1], i + 2
    return None


def _counted_by_two(word: str) -> str:
    """What kind of part a word names, if its number may have two parts: "figure 3.4". ("Section 4.2" is headed "4.2".)"""
    kind = _KINDS.get(word, "")
    return "" if kind == "section" or kind in HOLDING else kind


def parts(written: list[str], words: list[str], query: bool = False) -> list[tuple[int, int, str]]:
    """The numbered parts a run of words names: (the place of its first word, the place after its last, "chapter#4").
    written: the words as they stand, for their capitals: "Part I" is a part, "the part I like" isn't.
    query: also as people say it ("the seventh canto", and "section 4.2" for what is headed "4.2"), and page numbers, which
    in a text only point somewhere else."""
    out: list[tuple[int, int, str]] = []
    for i, word in enumerate(words):
        if not query and word not in _KINDS:
            continue
        at = i + 1 + (words[i + 1:i + 2] in (["no"], ["number"], ["nr"], ["the"], ["page"]))
        n, after = number_at(words, at)
        ends = after == len(words) or words[after] in _KINDS  # "act i scene ii"
        if n == 1 and words[at] == "i" and written[i][0].islower() and not (query and ends):
            n = 0  # "the page I was on"
        if word in _KINDS:
            if not query and (kind := _counted_by_two(word)) and (two := _in_two(words, at)):  # (for a query see `codes`)
                out.append((i, two[2], f"{kind}#{two[0]}.{two[1]}"))
            if (query and at < len(words) and re.fullmatch(r"\d+(?:\.\d+)+", words[at])
                    and (_KINDS[word] == "section" or _KINDS[word] in HOLDING)):  # (a table's number isn't a section's)
                out.append((i, at + 1, words[at]))
                continue
            if not n and at < len(words) and words[at] in _ORDINALS:  # "Canto quinto", "Book the First"
                n, after = _ORDINALS[words[at]], at + 1
            if (not n and _KINDS[word] == "appendix" and at < len(words) and len(words[at]) == 1
                    and (query or written[at].isupper())):  # "Appendix B", but not "the appendix a reader needs"
                n, after = words[at], at + 1
            if n:
                out.append((i, after, f"{_KINDS[word]}#{n}"))
        elif word in PAGE_WORDS and n and not (out and out[-1][1] > i) and words[i - 1:i] != ["s"]:  # "S&P 500"
            # A page with a Roman number has it as it is written: "page xii" isn't page 12.
            out.append((i, after, f"{'printed' if word == 'printed' else 'page'}#{words[at] if roman(words[at]) else n}"))
        elif i + 1 < len(words) and words[i + 1] in _KINDS and (word in _ORDINALS
                                                                or re.fullmatch(r"\d+(st|nd|rd|th)", word)):
            n, first = _ORDINALS.get(word) or int(word[:-2]), i
            if i and n < 10 and _NUMBERS.get(words[i - 1], 0) >= 20:  # "the twenty-first canto"
                n, first = n + _NUMBERS[words[i - 1]], i - 1
            out.append((first, i + 2, f"{_KINDS[words[i + 1]]}#{n}"))
    return out


def numbered(text: str) -> list[tuple[int, int]]:
    """The numbers that lines begin with, or the rows of a table, and where: (the place of the line's first character, 12)
    for "12. What is..." and "| 12 | What is... |"."""
    return [(m.start(), int(m[1] or m[2])) for m in _NUMBERED.finditer(text)]


def codes(words: list[str]) -> list[tuple[int, int, list[str]]]:
    """What people ask for as "figure 3-4", "exercise 13 of chapter 4" or "brief exercise 4-2", by the names that a book
    may head it with: (the place of its first word, the place after its last, ["exercise#4.13", "e4 13", "ex4 13"...])."""
    chapters = (number_at(words, i + 1)[0] for i, word in enumerate(words) if _KINDS.get(word) == "chapter")
    chapter = next(filter(None, chapters), 0)
    out = []
    for i, word in enumerate(words[:-1]):  # and the other way round: "E4-13" may be "EXERCISE 4-13" in the solutions
        if (m := re.fullmatch(r"([a-z]{1,2})(\d{1,3})", word)) and re.fullmatch(r"\d{1,3}[a-z]?", words[i + 1]):
            out += [(i, i + 2, [f"{kind}#{m[2]}.{words[i + 1]}"]) for kind, short in _HEADED.items() if m[1] in short]
    for i in range(1, len(words)):
        two = _in_two(words, i)
        if not two and chapter and re.fullmatch(r"\d{1,3}[a-z]?", words[i]):
            two = str(chapter), words[i], i + 1
        if two:
            first, second, after = two
            number, kind = f"{first} {second}", _counted_by_two(words[i - 1])
            if i > 1:
                out.append((i - 2, after, [f"{words[i - 2][:1]}{words[i - 1][:1]}{gap}{number}" for gap in ("", " ")]))
            if kind:
                short = [f"{s}{gap}{number}" for s in _HEADED.get(kind, ()) for gap in ("", " ")[:len(s)]]
                out.append((i - 1, after, [f"{kind}#{first}.{second}", *short]))
    return out


_AT_ITSELF = re.compile(r"^(?:#{1,6} |\| )?([^\W\d_]+)\.? ?(\d{1,3})(?:[.\u2010-\u2013-](\d{1,3}[A-Za-z]?))?\b(?!\.\d)(\.?)"
                        r"(?=:|\W*(?:[^\W\d_a-z]|$))", re.MULTILINE)


def headed(text: str) -> list[str]:
    """The figures, tables and exercises that a page itself has, by the lines that begin with the name of one: "figure#3.4"
    for "Figure 3-4 The cycle" and "exercise#4.13" for "E4-13", but nothing for "Figure 3-4 shows"."""
    out = []
    for m in _AT_ITSELF.finditer(text):
        word = fold(m[1])
        kind = _counted_by_two(word) or next((k for k, short in _HEADED.items() if m[3] and word in short), "")
        # (In "as is shown in / Figure 3.4. The owner" it is a sentence that ends there.)
        if kind and not (m[4] and text[:m.start()].rstrip()[-1:].isalnum()):
            out.append(f"{kind}#{m[2]}.{m[3].lower()}" if m[3] else f"{kind}#{int(m[2])}")
    return out


# Letters that stand for a name, with signs between them. (The first is a quick look, for most pages have none.)
_SIGNED = re.compile(r"[A-Z][.&/][A-Z]")
_INITIALS = re.compile(r"(?<![\w&/.])(?:(?:[A-Z]{1,2}[&/])+[A-Z]{1,2}(?![\w&/])|(?:[A-Z]\.){2,}(?:[A-Z]\b(?!\.))?)")


def initials(text: str) -> list[tuple[int, int, str]]:
    """The names in a text that are letters with signs between them, "PP&E", "A/R" or "F.O.B.", as others write them: (the
    place of the first letter, the place after the last, "ppe")."""
    found = _INITIALS.finditer(text) if _SIGNED.search(text) else ()
    return [(m.start(), m.end(), re.sub(r"\W", "", m[0]).lower()) for m in found]


def number_of(title: str) -> str:
    """What a part is asked for by, if its title begins with that: "chapter#4" for "Chapter 4 Leases", "4.2" for "4.2 Tax"."""
    written = split(title)
    words = [fold(w) for w in written]
    said = words[0] if words and re.match(r"\d+\.\d", words[0]) else ""
    return next((part for first, _, part in parts(written, words) if first == 0), said)


def names(text: str, page_number: bool = False) -> list[str]:
    """The words of a heading or of a file's name, with the numbered parts it names. page_number: without a bare number
    at either end, which there is the page's own ("Leases 131") and not something the heading says."""
    written = split(text)
    words = [fold(w) for w in written]
    found = parts(written, words)
    out = words + [part for _, _, part in found] + [w for word in words if not word.isalpha() for w in also(word)]
    for i in (0, len(words) - 1) if page_number and len(words) > 1 else ():
        if words[i].isdecimal() and not any(first <= i < after for first, after, _ in found):
            out[i] = ""
    return [w for w in out if w]


# ---------------------------------------------------------------------------
# Other forms and other spellings of a word
# ---------------------------------------------------------------------------

_HISSING = ("s", "x", "z", "ch", "sh")  # endings whose plural adds "es"
_CONJUGATED = ("ed", "ing", "ings", "ment", "ments")
_DOUBLES = re.compile(r"[^aeiou]*[aeiouy][^aeiouwxy]")  # "plan" doubles its n: "planned" comes from it, "planed" doesn't
_SYLLABLES = re.compile(r"(?:[aeiou]|(?<![aeiou])y)+(?:[^aeiouy]|(?<=[aeiou])y)+")

# Endings that make another word on the same matter: "depreciate", "depreciation", "depreciable". Only words that share
# two syllables or more are taken for relatives. A shorter start says nothing ("par" and "parent", "annual" and "annuity",
# "fact" and "factor"), and neither do the endings for people: a lessor isn't a lessee, and has nothing to do with "less".
_FAMILIES = tuple(frozenset(["", *endings.split()]) for endings in (
    "s e es ed ing ings ment ments ement ements ion ions ation ations ition itions able ible ate ates ated ating ize izes "
    "ized izing ization izations ise ises ised ising isation ity ities ly ness ure ures",
    "s e es ed ing ings al als ally"))
_STATES = frozenset("ant ants ance ances ancy ent ents ence ences ency encies".split())
# The endings of nouns and adjectives in other languages, by alphabet.
_CASES = tuple((first, last, frozenset(["", *map(fold, endings.split())])) for first, last, endings in (
    ("α", "ω", "ος ου ον οι ων ους α ας η ης ες ο ω ι εις εως ει ουν ατα ατος ατων"),
    ("а", "я", "а я о е ы и у ю ь й ой ей ий ый ая яя ое ее ые ие ую юю ом ем им ым ам ям ах ях ов ев ами ями ого его ому "
               "ему ыми ими ых их ия ию ией ение ения ении"),
))


def plurals(word: str) -> list[str]:
    """A word's regular plural and singular: "lease" also finds "leases", and "liabilities" finds "liability". Some of
    the spellings aren't words ("taxe" for "taxes"); the pages decide, and one that no page uses matches nothing."""
    if not word.isalpha() or len(word) < 3:
        return []
    forms = [word + ("es" if word.endswith(_HISSING) else "s")]
    if word.endswith("y"):
        forms.append(word[:-1] + "ies")
    if word.endswith("ies"):
        forms.append(word[:-3] + "y")
    if word.endswith("es") and word[:-2].endswith(_HISSING):
        forms.append(word[:-2])
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        forms.append(word[:-1])
    return [f for f in forms if len(f) >= 3]


def _forms_of(base: str) -> set[str]:
    """The regular forms of an English word: "plan", "plans", "planned", "planning"."""
    if base.endswith("e"):
        stems = [base[:-1], base] if base.endswith("ee") else [base[:-1]]
    else:
        stems = [base + base[-1]] if _DOUBLES.fullmatch(base) else [base, base + base[-1]]
    out = {base, *plurals(base), *(stem + ending for stem in stems for ending in ("ed", "ing", "ings"))}
    if base.endswith("y"):
        out.add(base[:-1] + "ied")
    return out | {base + "ment", base + "ments"} if len(base) > 3 else out


def inflected(word: str) -> set[str]:
    """An English word in its other regular forms, and in those of a word it may itself be a form of: "planned" also finds
    "plan" and "planning", and "statement" finds "state". (Of spellings that aren't words, the same holds as above.)"""
    if not word.isascii() or not word.isalpha() or len(word) < 3:
        return set()
    bases = {word, *plurals(word)} | ({word[:-3] + "y"} if word.endswith("ied") else set())
    for ending in _CONJUGATED:
        stem = word.removesuffix(ending)
        if stem != word and len(stem) > 2 and re.search("[aeiouy]", stem):
            bases |= {stem, stem + "e", stem[:-1] if stem[-1] == stem[-2] else stem}
    return set().union(*(forms for forms in map(_forms_of, bases) if word in forms)) - {word}


def related(word: str, beginning: Callable[[str], list[str]], syllables: int = 2) -> list[str]:
    """The known words that come from the same word as this one. beginning: gives the known words that begin with some
    letters. syllables: how many the two must share, at least."""
    if not word.isalpha() or len(word) < 4:
        return []
    cases = next((endings for first, last, endings in _CASES if first <= word[0] <= last), None)
    out = []
    for endings in [cases] if cases else [*_FAMILIES, _STATES]:
        for stem in {word[:len(word) - len(e)] for e in endings if word.endswith(e)}:
            if len(stem) < 3 or (not cases and len(_SYLLABLES.findall(stem)) < syllables):
                continue
            root = stem[:-1] if stem != word and stem[-1] == stem[-2] else stem  # "deferr-al" comes from "defer"
            for other in beginning(root):
                rest = other[len(root):]
                if rest in endings or (rest[:1] == root[-1] and rest[1:] in endings):
                    out.append(other)
    return out


def one_off(word: str) -> set[str]:
    """Every spelling one letter away: one left out, put in or changed, or two next to each other swapped."""
    first, last = next(((a, z) for a, z, _ in _CASES if a <= word[0] <= z), ("a", "z"))
    cuts = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    out = {a + b[1:] for a, b in cuts if b} | {a + b[1] + b[0] + b[2:] for a, b in cuts if len(b) > 1}
    for c in map(chr, range(ord(first), ord(last) + 1)):
        out |= {a + c + b for a, b in cuts} | {a + c + b[1:] for a, b in cuts if b}
    return out


# ---------------------------------------------------------------------------
# A page's text once it has been taken out of its file
# ---------------------------------------------------------------------------

_HYPHENS = ("-\n", "\u2010\n", "\u00ad\n")
_CUT = re.compile(r"(?<![^\W\d_])([^\W\d_]{2,})[-\u2010\u00ad]\n[ \t]*([^\W\d_]{2,})")
_STRAY_ACCENT = re.compile(r"(?<=[^\W\d_])[´`¨ˆ˜¸](?=[^\W\d_])")  # "caf´e", as PDFs made with TeX have it
_JOINED = str.maketrans({"\u00ad": None, "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"})


def has_cuts(pages: list[str]) -> bool:
    """Whether words are cut at the ends of lines, as in a book set in even columns."""
    return any(h in text for text in pages for h in _HYPHENS)


def vocabulary(pages: list[str]) -> set[str]:
    """Every word of a file, but for the halves of those cut at the end of a line."""
    written: set[str] = set()
    for text in pages:
        written.update(split(_CUT.sub(" ", text)))
    return {fold(w) for w in written}


def mend(text: str, known: Container[str]) -> str:
    """A page's text with its words put back together. known: the file's words, which say whether a word cut at the end
    of a line was one word ("recog-nized") or two with a hyphen between them ("long-term")."""
    def join(m: re.Match) -> str:
        a, b = fold(m[1]), fold(m[2])
        return f"{m[1]}-{m[2]}" if a in known and b in known and a + b not in known else m[1] + m[2]
    if any(h in text for h in _HYPHENS):
        text = _CUT.sub(join, text)
    if text.isascii():
        return text
    return _STRAY_ACCENT.sub("", in_line(unicodedata.normalize("NFC", text).translate(_JOINED)))


def is_spaced(line: str) -> bool:
    """Whether a line is set with spaces between its letters, as some headings are."""
    return len(line) > 6 and line.count(" ") > 0.38 * len(line)


def close_up(line: str, known: Container[str]) -> str:
    """A heading without the spaces between its letters: "C H A P T E R I V" -> "chapter iv". Empty when the letters don't
    come out as words of the file."""
    out: list[str] = []
    for piece in re.split(r"[^\w ]+", fold(line)):
        letters = piece.replace(" ", "")
        ends: list[list[str] | None] = [[]]  # the words that the first 0, 1, 2... letters make up; None where they make none
        for end in range(1, len(letters) + 1):
            for start in range(max(0, end - 25), end):  # the longest last word first
                word = letters[start:end]
                if ends[start] is not None and (word in _KINDS or word.isdecimal() or roman(word) or word == "a"
                                                or (len(word) > 1 and word in known)):
                    ends.append(ends[start] + [word])
                    break
            else:
                ends.append(None)
        out += ends[-1] or []
    return " ".join(out) if any(len(w) > 2 and w.isalpha() for w in out) else ""


_HEADING = re.compile(r"#{1,6} \S|\d+(?:\.\d+)+\.? +[^\W\d_a-z]|[A-Z]{2,}-\d+\b")  # "## Leases", "4.2 Leases", "MCQ-0412"
_OPTION = re.compile(r"\(?[A-Ha-h][.)] ")  # "A. Debit cash", an answer to pick
_REFERENCE = re.compile(r"\b(?:pp?\.|[Pp]age) ?\d")
_LAST_NUMBER = re.compile(r"(?:^|[^\d.,])(\d{1,4})$")


def is_list(text: str, lines: list[str]) -> bool:
    """Whether a page is a table of contents or an index: it names everything and explains nothing."""
    if len(lines) < 8:
        return False
    # In a table of contents most lines end in a page number, and the numbers rise; those of a table of figures don't.
    ends = [int(m[1]) for line in lines if line[-1].isdecimal() and len(line) < 90 and (m := _LAST_NUMBER.search(line))]
    if len(ends) >= max(8, len(lines) / 2) and sum(a <= b for a, b in zip(ends, ends[1:])) >= 0.8 * (len(ends) - 1):
        return True
    return len(_REFERENCE.findall(text)) >= max(5, len(lines) / 4)


def headings(lines: list[str]) -> list[str]:
    """The lines of a page that look like headings: short ones at its top, and numbered or capital ones further down.
    Three or more of those in a row are a list of sections, not headings, and so are two answers to pick from."""
    typical = sorted(map(len, lines))[len(lines) // 2] if lines else 0
    def heads(i: int, line: str) -> bool:
        if not 0 < len(line) <= 70 or line[-1] in ".,;" or not (line[0].isupper() or line[0].isdecimal() or line[0] == "#"):
            return False
        kind, _, rest = line.partition(" ")
        return bool(_HEADING.match(line) or (len(line) > 5 and line.isupper())
                    or (rest[:1].isdecimal() and fold(kind) in _KINDS)
                    or (i < 4 and len(line) < 0.8 * typical and any(c.isalpha() for c in line)))
    out: list[str] = []
    row: list[str] = []
    for i, line in enumerate([*lines, ""]):
        if heads(i, line):
            row.append(line)
        else:
            start = i - len(row)
            if sum(bool(_OPTION.match(r)) for r in row) > 1:
                row = [r for r in row if not _OPTION.match(r)]
            out += row if len(row) < 3 else row[:max(0, 4 - start)]
            row = []
    return out
