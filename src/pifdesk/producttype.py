# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Does an annex condition ("Rinse-off hair products", "Other products except body lotion, eye shadow…") cover a product?

The wording of the annexes is read with a small, explicit vocabulary. A phrase made only of known terms is a conjunction
of their meanings; phrases joined by commas or "or" are alternatives; "except", "with the exception of" subtract. A phrase
with a word the vocabulary does not know makes the answer ``None`` (unknown): the caller must then not call the product
compliant. "Other products" is decided by the caller, from the conditions before it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from pifdesk.textnorm import fold


@dataclass(frozen=True)
class Kind:
    code: str
    it: str
    rinse_off: bool
    areas: frozenset[str]
    tags: frozenset[str] = field(default_factory=frozenset)


def _k(code: str, it: str, rinse: bool, areas: str, tags: str = "") -> Kind:
    return Kind(code, it, rinse, frozenset(areas.split()), frozenset(tags.split()))


KINDS: dict[str, Kind] = {
    k.code: k
    for k in (
        _k("shampoo", "Shampoo", True, "hair", "shampoo"),
        _k("conditioner", "Balsamo per capelli", True, "hair", "conditioner"),
        _k("shower_gel", "Bagnoschiuma / gel doccia", True, "skin body", "shower_gel"),
        _k("face_cream", "Crema viso", False, "skin face", "cream"),
        _k("body_lotion", "Lozione corpo", False, "skin body", "body_lotion"),
        _k("hand_cream", "Crema mani", False, "skin hands", "cream"),
        _k("sunscreen", "Crema solare", False, "skin face body", "sunscreen"),
        _k("toothpaste", "Dentifricio", True, "oral", "toothpaste"),
        _k("mouthwash", "Collutorio", True, "oral", "mouthwash"),
        _k("lipstick", "Rossetto", False, "lips face", "lipstick makeup"),
        _k("mascara", "Mascara", False, "eyes face", "mascara makeup"),
        _k("eyeliner", "Eyeliner", False, "eyes face", "eyeliner makeup"),
        _k("eye_shadow", "Ombretto", False, "eyes face", "eye_shadow makeup"),
        _k("roll_on_deodorant", "Deodorante roll-on", False, "skin body", "deodorant roll_on"),
        _k("spray_deodorant", "Deodorante spray", False, "skin body", "deodorant spray"),
        _k("nail_gel", "Smalto gel per unghie", False, "nails", "nail_gel"),
        _k("nail_polish", "Smalto per unghie", False, "nails", "nail_polish"),
        _k("hair_dye", "Tinta per capelli ossidativa", True, "hair", "hair_dye"),
        _k("fine_fragrance", "Profumo (extrait)", False, "skin body", "fine_fragrance fragrance"),
        _k("eau_de_toilette", "Eau de toilette", False, "skin body", "eau_de_toilette fragrance"),
        _k("face_powder", "Cipria in polvere libera", False, "skin face", "powder makeup"),
    )
}


@dataclass(frozen=True)
class Product:
    kind: str
    children_u3: bool = False
    spray: bool = False
    professional: bool = False

    @property
    def k(self) -> Kind:
        return KINDS[self.kind]

    def has(self, term: str) -> bool:
        return self.has3(term) is True

    def has3(self, term: str) -> bool | None:
        """Is the product one the term names? None when the kind and the flags do not say ('anti-dandruff' for a
        shampoo, 'children aged 6-10' for a mouthwash that is not for children under 3)."""
        k = self.k
        if term in NO_KIND:
            return False  # a product type none of the kinds is (depilatories, soap, hair waving products …)
        if term == "nonspray":
            return not self.has3("spray")
        if term == "mucous":
            # products applied on mucous membranes: the mouth and the lips are; skin, hair and nails are not; what is
            # applied near the eyes may or may not touch the conjunctiva
            return True if k.areas & {"oral", "lips"} else (None if "eyes" in k.areas else False)
        if term == "antidandruff":
            return None if "shampoo" in k.tags else False
        if term == "foundation":
            return None if "powder" in k.tags else False
        if term.startswith("users_above:"):
            n = int(term.split(":", 1)[1])
            if n <= 1:
                return None if self.children_u3 else True
            return False if self.children_u3 else None
        if term == "infants":
            return None if self.children_u3 else False
        if term == "children_6_10":
            return False if self.children_u3 else None
        if term == "self_tanning":
            # a self-tanner is a leave-on skin care product: a cream or a lotion may be one, nothing else is
            return (
                None
                if "skin" in k.areas and not k.rinse_off and not k.tags & {"fragrance", "deodorant", "powder", "makeup"}
                else False
            )
        if term == "whitening":
            return None if "oral" in k.areas else False
        if term == "rinse_off":
            return k.rinse_off
        if term == "leave_on":
            return not k.rinse_off
        if term == "spray":
            return self.spray or "spray" in k.tags
        if term == "children_u3":
            return self.children_u3
        if term == "adult":
            return not self.children_u3
        if term == "professional":
            return self.professional
        if term.startswith("area:"):
            return term[5:] in k.areas
        return term in k.tags


Pred = Callable[[Product], bool]

# product types that none of the kinds a product can be is (the list of kinds is closed: evals/HOLDOUT_FORMAT.md)
NO_KIND = {"depilatory", "hair_waving", "callosity", "soap", "astringent", "hair_lotion", "hardening", "concealer",
           "hair_dye_nonox", "cuticle", "foot"}  # fmt: skip

# (pattern on folded text, term). Longer phrases first: what a pattern consumes is not read again.
TERMS: list[tuple[str, str]] = [
    (
        r"non-?oxidative hair dyes? products?|non-?oxidative hair dye(?:ing)?s?|non-?oxidative hair colouring products?",
        "hair_dye_nonox",
    ),
    (r"oxidative hair dye products?|hair dye products?|hair colouring products?|hair dyes?", "hair_dye"),
    (
        r"hair waving(?: or straightening)?(?: products?)?|(?:hair )?straighten(?:ers?|ing)(?: products?)?|"
        r"hair lotions?",
        "hair_waving",
    ),
    (r"self-?tanning(?: products?)?", "self_tanning"),
    (r"tooth whitening(?: or bleaching)?(?: products?)?|(?:tooth )?bleaching products?", "whitening"),
    (r"foot care(?: products?)?|feet", "foot"),
    (r"(?:hair )?conditioners?", "conditioner"),
    (r"depilator(?:y|ies)|depilatories", "depilatory"),
    (r"callosity softener(?:/remover)?|callosity removers?", "callosity"),
    (r"nail cuticle solvents?|cuticle solvents?", "cuticle"),
    (r"nail hardening products?|hardening products?", "hardening"),
    (r"nail varnish(?:es)?|nail polish(?:es)?", "nail_polish"),
    (r"(?:body )?soaps?/shower gels?", "shower_gel"),
    (r"(?:bar |body )?soaps?", "soap"),
    (r"astringent lotions?", "astringent"),
    (r"blemish concealers?|concealers?", "concealer"),
    (r"anti-?dandruff(?: shampoos?)?", "antidandruff"),
    (r"(?:powder )?foundations?", "foundation"),
    (r"users above (\d+) years?(?: of age)?", "users_above"),
    (r"children between 6 months (?:and|to) 1 year(?: of age)?", "infants"),
    (r"children aged 6.10 years(?: of age)?", "children_6_10"),
    (r"products? applied on muc\w* membranes?|muc\w* membranes?", "mucous"),
    (r"non-?spray|non-?aerosol", "nonspray"),
    (r"artificial nail systems?", "area:nails"),
    (r"roll-on deodorants?", "roll_on"),
    (r"body lotions?", "body_lotion"),
    (r"eye shadows?", "eye_shadow"),
    (r"eye ?liners?", "eyeliner"),
    (r"mascaras?", "mascara"),
    (r"lipsticks?|lip salves?|lip make-up products?", "area:lips"),
    (r"fine fragrances?", "fine_fragrance"),
    (r"eau de toilette", "eau_de_toilette"),
    (r"(?:hydroalcoholic-based |hydroalcoholic )?fragrances?(?: products?)?", "fragrance"),
    (r"hand wash(?:es)?|hand soaps?", "hand_wash"),
    (r"shower gels?(?:/bath products?)?|bath products?", "shower_gel"),
    (r"tooth ?pastes?", "toothpaste"),
    (r"mouthwash(?:es)?|mouth rinses?", "mouthwash"),
    (r"deodorants?(?: and anti-?perspirants?)?|anti-?perspirants?", "deodorant"),
    (r"sunscreen products?|sun protection products?", "sunscreen"),
    (
        r"(?:propell[ae]nt |pump )?spray(?:able)? products?|aerosol(?: spray)? products?|sprays?|aerosols?|propell[ae]nts?",
        "spray",
    ),
    (r"loose powder form|talcum powders?|powdery|powders?", "powder"),
    (r"children (?:under|below) (?:3|three) years(?: of age)?", "children_u3"),
    (r"children above 10 years of age and adults|adults?", "adult"),
    (r"professional use", "professional"),
    (r"rinse[- ]off", "rinse_off"),
    (r"leave[- ]on", "leave_on"),
    (r"oral(?: hygiene)?|mouth", "area:oral"),
    (r"hair", "area:hair"),
    (r"face|facial", "area:face"),
    (r"lips?", "area:lips"),
    (r"(?:colouring |dyeing )?eyelash(?:es)?(?: and eyebrows?)?|eyebrows?", "area:eyelashes"),
    (r"eyes?|eye area", "area:eyes"),
    (r"nails?", "area:nails"),
    (r"hands?", "area:hands"),
    (r"skin", "area:skin"),
    (r"body", "area:body"),
    (r"make-?up removers?", "makeup_remover"),
    (r"make-?up", "makeup"),
    (r"creams?", "cream"),
    (r"shampoos?", "shampoo"),
]
_TERMS = [(re.compile(rf"\b(?:{p})\b"), t) for p, t in TERMS]
_FILLER = {"products", "product", "cosmetic", "cosmetics", "intended", "to", "be", "applied", "on", "the", "for", "use",
           "used", "in", "of", "form", "preparations", "applications", "general", "consumers", "only", "a", "an", "with",
           "make", "up", "and", "other", "type", "types", "parts", "areas", "area", "substance", "substances",
           "care", "all"}  # fmt: skip
# words of a phrase the vocabulary does not know that may negate or widen what it names: with one of them left over, a
# phrase is never decided from its known terms alone
_NEGATING = {"non", "not", "no", "without", "free", "except", "excluding", "than", "any", "including"}
_EXCEPT = re.compile(r"\b(?:with the exception of|except(?: for)?|excluding|other than|apart from)\b")


def read_phrase(phrase: str) -> tuple[list[str], list[str]]:
    """(terms of one phrase, the words left that the vocabulary does not know)."""
    t = fold(phrase)
    found: list[str] = []
    for rx, term in _TERMS:
        m = rx.search(t)
        if m:
            found.append(f"{term}:{m.group(1)}" if term == "users_above" else term)
            t = rx.sub(" ", t)
    return found, [w for w in re.findall(r"[a-z]+", t) if w not in _FILLER]


def phrase_terms(phrase: str) -> list[str] | None:
    """Terms of one phrase, or None when a word in it is not in the vocabulary."""
    found, rest = read_phrase(phrase)
    return None if rest else found


def conjunction(terms: list[str], p: Product) -> bool | None:
    got = [p.has3(term) for term in terms]
    return False if False in got else (None if None in got else True)


def clause(text: str, p: Product) -> bool | None:
    """Alternatives joined by commas / 'or' / ';' / 'and'; each a conjunction of terms. A phrase with words the
    vocabulary does not know ('Hair waving products for professional salons', 'Solvent in hair dye products') is
    still decided when one of its known terms excludes the product: the unknown words can only narrow it. 'Body and
    face rinse-off products': an area alone before 'and' takes the qualifiers of the phrase after it."""
    text = re.sub(r",?\s*\bincluding\b.*$", "", text)  # 'Body products, including … spray products': only widens
    text = re.sub(r",?\s*\bnot in (?:the )?form of (?:an? )?(?:spray|aerosol)s?\b", " non-spray", text)
    text = re.sub(r"\bbetween (\S+ \S+) and\b", r"between \1 to", text)  # '6 months and 1 year' is one range
    if re.search(r"\bcontaining\b", text):
        # 'Hair straighteners containing two components: …': a qualifier that only narrows; decided only when the
        # product is already outside what it qualifies
        return False if clause(re.split(r"\bcontaining\b", text, maxsplit=1)[0], p) is False else None
    text = re.sub(r"\((?:\s*[\w-]+ and non-?[\w-]+,?)+\)", " ", text)  # '(spray and non-spray)': every variant
    phrases = [x.strip() for x in re.split(r",|;|\bor\b|\band/or\b|\band\b(?! antiperspirant| adults)", text) if x.strip()]
    if not phrases:
        return None
    read = [read_phrase(ph) for ph in phrases]
    for i, (terms, rest) in enumerate(read[:-1]):
        nxt = read[i + 1][0]
        if terms and not rest and all(t.startswith("area:") for t in terms) and "product" not in fold(phrases[i]):
            read[i] = ([*terms, *(t for t in nxt if not t.startswith("area:"))], rest)
    any_unknown = False
    for terms, rest in read:
        if rest:
            if terms and not set(rest) & _NEGATING and conjunction(terms, p) is False:
                continue  # a known term already excludes the product
            any_unknown = True
            continue
        if not terms:
            continue  # only filler words ("products")
        got = conjunction(terms, p)
        if got is True:
            return True
        if got is None:
            any_unknown = True
    return None if any_unknown else False


def is_other(text: str) -> bool:
    return bool(re.match(r"^\s*(?:all )?other (?:cosmetic )?products\b|^\s*others?\b", fold(text)))


def is_all(text: str) -> bool:
    t = fold(text).strip(" .;")
    return t == "" or bool(re.match(r"^all (?:cosmetic )?products\b", t))


def is_deleted(text: str) -> bool:
    """A row the consolidated text keeps only as 'Moved or deleted': it regulates nothing any more."""
    return bool(re.match(r"^\s*(?:moved or deleted|deleted|moved)\s*\.?\s*$", fold(text)))


def covers(text: str, p: Product) -> bool | None:
    """Does the product-type text cover the product? None when the vocabulary cannot tell.

    The product-type column can also say where a substance may NOT be used ('Not to be used in products applied on
    mucous membranes', Annex IV) or combine a scope with an exclusion on two lines ('Use only in rinse-off products' /
    'Not to be used in oral products'): each line must allow the product."""
    lines = [x for x in (text or "").split("\n") if x.strip()]
    if len(lines) > 1:
        got = [covers(x, p) for x in lines]
        return False if False in got else (None if None in got else True)
    if is_deleted(text or ""):
        return False
    t = fold(text).strip(" .;:")
    m = re.match(r"^(?:to be )?used? only in\s+(.*)$|^only (?:for|in)\s+(.*)$", t)
    if m:
        t = (m.group(1) or m.group(2) or "").strip()
    if re.match(r"^(?:not to be used|no use)\b", t):
        hits = [violates3(r, p) for r in not_in(t)]
        if not hits or any(r.unread for r in not_in(t)):
            return None
        return False if True in hits else (None if None in hits else True)
    if _BRACKET_EXCEPT.search(t):
        return covers_alternatives(t, p)
    parts = _EXCEPT.split(t, maxsplit=1)
    main = parts[0]
    exc = parts[1] if len(parts) > 1 else ""
    if is_all(main) or is_other(main):
        base: bool | None = True
    else:
        base = clause(main, p)
    if base is False:
        return False
    if exc:
        hit = clause(exc, p)
        if hit is True:
            return False
        if hit is None:
            return None
    return base


_BRACKET_EXCEPT = re.compile(r"\(\s*(?:with the exception of|except(?: for)?|excluding|other than)\s+([^()]*)\)")
_ALT = re.compile(r",|;|or\b|and\b")


def top_level(text: str, sep: re.Pattern[str]) -> list[str]:
    """Split on ``sep`` only outside brackets, at the start of a word."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        depth += 1 if ch == "(" else -1 if ch == ")" else 0
        if depth == 0 and ch != ")" and (i == 0 or not text[i - 1].isalnum()):
            m = sep.match(text, i)
            if m:
                parts.append(text[start:i])
                start = m.end()
    return [x.strip() for x in [*parts, text[start:]] if x.strip()]


def covers_alternatives(t: str, p: Product) -> bool | None:
    """Alternatives that each carry their own exception in brackets ('Leave-on skin products (except face makeup, …)
    and leave on hair products (except spray/aerosol products)', III/324): an alternative covers the product when its
    main phrase does and its bracketed exception does not. Brackets that are not an exception stay in the phrase."""
    results: list[bool | None] = []
    for alt in top_level(t, _ALT):
        excepts = _BRACKET_EXCEPT.findall(alt)
        r = covers(_BRACKET_EXCEPT.sub(" ", alt), p)
        for exc in excepts:
            hit = clause(exc, p)
            if r is not False:
                r = False if hit is True else (None if hit is None else r)
        results.append(r)
    if True in results:
        return True
    return None if None in results else False


def max_scope(max_text: str) -> str:
    """'1,4 % in fine fragrance' -> 'fine fragrance' (the product type written into the limit cell); '' if none."""
    m = re.search(r"%\s*(?:\([^)]*\)\s*)?in\s+(.+)$", max_text.strip(), re.I)
    return m.group(1).strip(" .;") if m else ""


@dataclass(frozen=True)
class Restriction:
    """One restriction read from the 'Other' column. ``code`` names its kind; a 'not_in' restriction carries what it
    forbids: the product terms (any one of them hits; '*' = every product), an age (children under N years: hits a
    product for children under 3 when N >= 3), and exception terms that lift it."""

    code: str  # "not_in", "professional", "not_preservative", "label_list"
    text: str
    targets: tuple[tuple[str, ...], ...] = ()  # alternatives, each a conjunction of terms
    age: int | None = None
    exceptions: tuple[str, ...] = ()
    unread: bool = False  # the sentence names something the vocabulary does not know (only the known part is checked)


RESTRICTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bprofessional use\b|\bsold to dental practitioners\b"), "professional"),
    (re.compile(r"for purposes other than inhibiting the development of micro-?organisms"), "not_preservative"),
    (re.compile(r"(?:must|shall) be indicated (?:as .{1,40} )?in the list of ingredients"), "label_list"),
]  # fmt: skip

# what a 'not to be used in …' sentence can name, longest first (folded text)
_USE_TERMS: list[tuple[str, tuple[str, ...]]] = [
    (r"applications? that may lead to exposure of the end.?user.?s lungs by inhalation|exposure of the end.?user.?s lungs by inhalation", ("spray",)),
    (r"aerosol dispensers?(?: \(sprays?\))?|aerosols?(?: \(sprays?\))?|spray(?:able)? products?|sprays?", ("spray",)),
    (r"body lotions?(?: and body creams?)?|body creams?", ("body_lotion",)),
    (r"leave-on products? designed for application on the nappy area", ("leave_on", "area:body")),
    (r"products? applied on muc\w* membranes?|muc\w* membranes?", ("mucous",)),
    (r"bath products?(?:/| and | or )?shower gels?|shower gels?|bath products?", ("shower_gel",)),
    (r"toothpastes?", ("toothpaste",)),
    (r"mouthwash(?:es)?", ("mouthwash",)),
    (r"shampoos?", ("shampoo",)),
    (r"sunscreen products?(?: and products marketed for exposure to natural(?:/| or )artificial uv light)?", ("sunscreen",)),
    (r"oral products?|products? for oral(?: hygiene)?|oral", ("area:oral",)),
    (r"lip products?|lips?", ("area:lips",)),
    (r"eye products?|eyes?", ("area:eyes",)),
    (r"leave-on products?", ("leave_on",)),
    (r"rinse-off products?", ("rinse_off",)),
]  # fmt: skip
_USE = [(re.compile(rf"\b(?:{p})"), t) for p, t in _USE_TERMS]
_AGE = re.compile(r"(?:children|a person|persons) under (\d+|three|six|ten) years(?: of age)?")
_WORDS = {"three": 3, "six": 6, "ten": 10}
_EXC = re.compile(r",?\s*\b(?:with the exception of|except(?: for| in)?|other than)\b")
_FILL = {"in", "and", "or", "products", "product", "preparations", "preparation", "intended", "for", "on", "of", "the",
         "designed", "application", "used", "be", "to", "not", "a", "applications", "marketed", "k", "d", "f"}  # fmt: skip


def _terms_of(text: str) -> tuple[list[tuple[str, ...]], bool]:
    """Product terms a phrase names, and whether words were left the vocabulary does not know."""
    found: list[tuple[str, ...]] = []
    for rx, terms in _USE:
        if rx.search(text):
            found.append(terms)
            text = rx.sub(" ", text)
    rest = [w for w in re.findall(r"[a-z]+", text) if w not in _FILL]
    return found, bool(rest)


def not_in(sentence: str) -> list[Restriction]:
    """'Not to be used in X, Y and Z (other than W)' / 'No use in X' / 'Not to be used on a person under N years'.
    'products for children under 3' is an item of its own (any product for them); 'toothpaste intended for children
    under 6' qualifies the item it follows."""
    t = fold(sentence).replace("’", "'").strip()
    m = re.search(r"\b(?:not to be used|no use)\s+(?:in|on)\b(.*)", t)  # '… with nitrosating systems': not a type
    if m is None:
        return []
    body = m.group(1)
    exc_text = " ".join(re.findall(r"\((?:other than|except(?: for| in)?) ([^)]*)\)", body))
    body = re.sub(r"\((?:other than|except(?: for| in)?) [^)]*\)", " ", body)
    parts = _EXC.split(body, maxsplit=1)
    body, exc_text = parts[0], f"{exc_text} {parts[1] if len(parts) > 1 else ''}"
    exceptions = tuple(x for f in _terms_of(exc_text)[0] for x in f)
    out: list[Restriction] = []
    age = None
    a = _AGE.search(body)
    if a:
        age = int(_WORDS.get(a.group(1), a.group(1)))
        before = body[: a.start()]
        standalone = re.search(r"(?:^|,|\bin\b)\s*(?:(?:preparations?|products?)\s+for|a person|persons)\s*$", before.strip())
        if standalone or not before.strip():
            out.append(Restriction("not_in", sentence.strip(), (("*",),), age, exceptions))
            age = None
        body = before + " " + body[a.end() :]
        body = re.sub(r"\b(?:preparations?|products?)\s+(?:intended\s+)?for\s*(?=,|$)", " ", body)
    found, unread = _terms_of(body)
    if " inhalation" in t and ("spray",) in found and len(found) > 1:
        found = [tuple(sorted({x for f in found for x in f}))]  # 'sunscreen products that may lead to … inhalation'
    if found:
        out.append(Restriction("not_in", sentence.strip(), tuple(found), age, exceptions, unread))
    return out


def restrictions(other: str) -> list[Restriction]:
    t = fold(other).replace("’", "'")
    out = [Restriction(code, other) for rx, code in RESTRICTIONS if rx.search(t)]
    joined = re.sub(r"\b((?:not to be used|no use) (?:in|on))\s*\n\s*", r"\1 ", other or "", flags=re.I)  # III/321
    for sentence in re.split(r"(?<=\.)\s+|\n|;", joined):
        out += not_in(sentence)
    return out


def violates(r: Restriction, p: Product) -> bool:
    return violates3(r, p) is True


def violates3(r: Restriction, p: Product) -> bool | None:
    """Does the product break the restriction? None when its kind does not say (applied on mucous membranes, for an
    eye product)."""
    if r.code == "professional":
        return not p.professional
    if r.code != "not_in":
        return False
    if r.age is not None and not (p.children_u3 and r.age >= 3):
        return False
    if any(p.has(x) for x in r.exceptions):
        return False
    hits = [conjunction([x for x in alt if x != "*"], p) if alt != ("*",) else True for alt in r.targets]
    return True if True in hits else (None if None in hits else False)


def label_threshold(other: str, p: Product) -> str | None:
    """For fragrance allergens: the concentration above which the name must be in the ingredient list, for this product."""
    t = fold(other)
    leave = re.search(r"(\d+(?:[.,]\d+)?)\s*%\s*in leave-on", t)
    rinse = re.search(r"(\d+(?:[.,]\d+)?)\s*%\s*in rinse-off", t)
    if leave or rinse:
        m = rinse if p.k.rinse_off else leave
        return m.group(1).replace(",", ".") if m else None
    m = re.search(r"exceeds?:?\s*(\d+(?:[.,]\d+)?)\s*%", t)
    return m.group(1).replace(",", ".") if m else None
