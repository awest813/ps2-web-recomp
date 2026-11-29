#!/usr/bin/env python3
"""Length-safe English dialogue, menu, skill, item, and bio polisher for Namco x Capcom (TransGen Final-A).

Scans SLPS_255.05, DATA/STATIC.FAC, and DATA/LOGICBIN.FAC in games/nxc/disc.iso
and generates exact, byte-length-preserving (zero pointer shift) polish writes.

Usage:
  python scripts/nxc_en/polish_text.py --audit [--iso path/to/disc.iso]
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import disc as disc_mod  # noqa: E402

# ---------------------------------------------------------------------------
# Curated phrase-level polish for menus, system prompts, skills, items & bios
# Every replacement MUST be <= the byte length of the target substring (or fit
# inside the string's trailing space padding).
# ---------------------------------------------------------------------------
CURATED_PHRASES: list[tuple[str, str]] = [
    # SLPS_255.05 system / menu / tutorial strings
    ("Sucess!", "Success!"),
    ("The data selected will load.", "Load the selected save data?"),
    ("When end,return to the dice hall.", "Return to the dice hall when done."),
    ("Bet money up,with continuous wins.", "Bet rises on winning streaks."),
    ("conditions.action order,team table and skill", "conditions, action order, team list & skill"),
    ("tutorial screen,are you sure?", "tutorial screen. Are you sure?"),
    # DATA/STATIC.FAC skills, items & unit bios
    ("Na,e:Aret All", "Name:Alert All"),
    ("The enemys bounces agaisnt walls.", "The enemy bounces off walls."),
    ("Rises faint attack value by 25%.", "Raises stun attack power by 25%."),
    ("Enemies' faint attack is", "Enemies' stun attack is"),
    ("- Attack & faint attack+", "- Attack & stun attack+"),
    ("faint attack", "stun attack"),
    ("A digger with a A class license.", "A digger with an A-class license."),
    ("Has the same strenght and skills ad the true Bravo Man.", "Has the same strength and skills as the true Bravoman."),
    ("A attack that is throwed a burning sword to the enemy,explodes at the impact.", "Throws a burning sword at the enemy; explodes on impact."),
    ("falling in the enemy head.", "falling on the enemy's head."),
    ("A beam is used as a sword,makes multihit combos.", "Uses a beam as a sword for multi-hit combos."),
    ("A multi hit spear attack,can poison the enemy.", "A multi-hit spear attack that can poison foes."),
    ("A devastating shout is performed,this skill is a little slow.", "Unleashes a devastating shout; a little slow."),
    ("Mystic words spoken;Red for Mage,Blue for Druid,Green for Wizard and yellow for random.", "Mystic words: Red=Mage, Blue=Druid, Green=Wizard, Yellow=Random."),
    ("Enables a action ", "Enables an action "),
    ("The Golem has poweful enrgy attacks.", "The Golem has powerful energy attacks."),
    ("ithout sucess.", "ithout success."),
    # Specific confirmed typos in LOGICBIN.FAC
    ("Okay,teh let's go everyone!", "Okay then, let's go everyone!"),
    ("As a goverment agent,is my duty", "As a government agent, it's my duty"),
    ("weild your fistswith fury.", "wield your fists with fury."),
    ("all life signs hav dissapeared", "all life signs have disappeared"),
    ("after thet clan was destroyed", "after that clan was destroyed"),
    ("Every time that sowrd shous up", "Every time that sword shows up"),
]

# ---------------------------------------------------------------------------
# Unambiguous whole-word spelling typos & missing apostrophes (case-preserved)
# ---------------------------------------------------------------------------
WORD_TYPOS: dict[str, str] = {
    "teh": "the",
    "recieve": "receive",
    "recieved": "received",
    "recieving": "receiving",
    "seperate": "separate",
    "seperated": "separated",
    "untill": "until",
    "definately": "definitely",
    "definetly": "definitely",
    "definitly": "definitely",
    "occured": "occurred",
    "occuring": "occurring",
    "begining": "beginning",
    "belive": "believe",
    "belived": "believed",
    "thier": "their",
    "wierd": "weird",
    "freind": "friend",
    "freinds": "friends",
    "enemys": "enemies",
    "enemie": "enemy",
    "eneimes": "enemies",
    "enemes": "enemies",
    "attak": "attack",
    "atack": "attack",
    "atacks": "attacks",
    "attck": "attack",
    "defece": "defense",
    "defese": "defense",
    "damge": "damage",
    "damgae": "damage",
    "strenght": "strength",
    "strengh": "strength",
    "strenth": "strength",
    "strngth": "strength",
    "healt": "health",
    "gaurd": "guard",
    "gaurdian": "guardian",
    "guaridan": "guardian",
    "sheild": "shield",
    "sowrd": "sword",
    "togehter": "together",
    "togther": "together",
    "togeter": "together",
    "becasue": "because",
    "becuse": "because",
    "beacuse": "because",
    "becuase": "because",
    "beucase": "because",
    "becouse": "because",
    "alot": "a lot",
    "agaisnt": "against",
    "agianst": "against",
    "goverment": "government",
    "sucess": "success",
    "sucessful": "successful",
    "sucessfully": "successfully",
    "persue": "pursue",
    "retieve": "retrieve",
    "appologize": "apologize",
    "desparate": "desperate",
    "existance": "existence",
    "experiance": "experience",
    "gaurantee": "guarantee",
    "immediatly": "immediately",
    "independant": "independent",
    "inteligence": "intelligence",
    "knowlege": "knowledge",
    "maintainance": "maintenance",
    "millenium": "millennium",
    "mischevious": "mischievous",
    "neccessary": "necessary",
    "noticable": "noticeable",
    "occassion": "occasion",
    "perseverence": "perseverance",
    "posession": "possession",
    "priviledge": "privilege",
    "recomend": "recommend",
    "refered": "referred",
    "relevent": "relevant",
    "rememeber": "remember",
    "remeber": "remember",
    "rember": "remember",
    "responsability": "responsibility",
    "sacrafice": "sacrifice",
    "sentance": "sentence",
    "similarily": "similarly",
    "sincerly": "sincerely",
    "suprise": "surprise",
    "suprised": "surprised",
    "tommorow": "tomorrow",
    "truely": "truly",
    "unfortunatly": "unfortunately",
    "fortunatly": "fortunately",
    "usefull": "useful",
    "villian": "villain",
    "villians": "villains",
    "speical": "special",
    "specail": "special",
    "battel": "battle",
    "diffrent": "different",
    "somthing": "something",
    "somethign": "something",
    "nothign": "nothing",
    "anythign": "anything",
    "alredy": "already",
    "happend": "happened",
    "hapened": "happened",
    "happenning": "happening",
    "interupt": "interrupt",
    "realy": "really",
    "finaly": "finally",
    "usualy": "usually",
    "usally": "usually",
    "posible": "possible",
    "imposible": "impossible",
    "terible": "terrible",
    "horible": "horrible",
    "powerfull": "powerful",
    "carefull": "careful",
    "helpfull": "helpful",
    "beautifull": "beautiful",
    "wonderfull": "wonderful",
    "peacefull": "peaceful",
    "gratefull": "grateful",
    "thankfull": "thankful",
    "doesnt": "doesn't",
    "didnt": "didn't",
    "dont": "don't",
    "cant": "can't",
    "wont": "won't",
    "isnt": "isn't",
    "arent": "aren't",
    "wasnt": "wasn't",
    "werent": "weren't",
    "havent": "haven't",
    "hasnt": "hasn't",
    "hadnt": "hadn't",
    "couldnt": "couldn't",
    "wouldnt": "wouldn't",
    "shouldnt": "shouldn't",
    "youre": "you're",
    "theyre": "they're",
    "whats": "what's",
    "thats": "that's",
    "whos": "who's",
    "theres": "there's",
    "heres": "here's",
    "throwed": "thrown",
    "falled": "fallen",
    "hitted": "hit",
    "runned": "ran",
    "catched": "caught",
    "teached": "taught",
    "buyed": "bought",
    "bringed": "brought",
    "charcter": "character",
    "charcters": "characters",
    "fighitng": "fighting",
    "strnage": "strange",
    "stange": "strange",
    "evryone": "everyone",
    "everyon": "everyone",
    "throught": "through",
    "throug": "through",
    "wiht": "with",
    "whith": "with",
    "whitin": "within",
    "whitout": "without",
    "wihout": "without",
    "tehre": "there",
    "hte": "the",
    "adn": "and",
    "taht": "that",
    "waht": "what",
    "woudl": "would",
    "coudl": "could",
    "shoudl": "should",
    "beign": "being",
    "doign": "doing",
    "goign": "going",
    "comign": "coming",
    "knwo": "know",
    "konw": "know",
    "jsut": "just",
    "abotu": "about",
    "acutally": "actually",
    "actualy": "actually",
    "basicaly": "basically",
    "completly": "completely",
    "espcially": "especially",
    "expecially": "especially",
    "generaly": "generally",
    "intresting": "interesting",
    "literaly": "literally",
    "normaly": "normally",
    "originaly": "originally",
    "particulary": "particularly",
    "personaly": "personally",
    "probaby": "probably",
    "probaly": "probably",
    "seriosly": "seriously",
    "suddently": "suddenly",
    "sudenly": "suddenly",
    "totaly": "totally",
    "wheter": "whether",
    "whcih": "which",
    "wich": "which",
    "alwyas": "always",
    "allways": "always",
    "anoter": "another",
    "anohter": "another",
    "aroudn": "around",
    "befor": "before",
    "befroe": "before",
    "betwen": "between",
    "beween": "between",
    "buisness": "business",
    "contol": "control",
    "controled": "controlled",
    "dangeous": "dangerous",
    "dangerus": "dangerous",
    "decison": "decision",
    "defeatd": "defeated",
    "destory": "destroy",
    "destoryed": "destroyed",
    "destoy": "destroy",
    "dificult": "difficult",
    "diffcult": "difficult",
    "disapear": "disappear",
    "disapeared": "disappeared",
    "dissapear": "disappear",
    "dissapeared": "disappeared",
    "engery": "energy",
    "enrgy": "energy",
    "enought": "enough",
    "enogh": "enough",
    "escpape": "escape",
    "everthing": "everything",
    "evrything": "everything",
    "exmaple": "example",
    "figher": "fighter",
    "figther": "fighter",
    "foward": "forward",
    "forwad": "forward",
    "futher": "further",
    "galxy": "galaxy",
    "heigth": "height",
    "heros": "heroes",
    "humman": "human",
    "hummans": "humans",
    "imporant": "important",
    "importnt": "important",
    "incredable": "incredible",
    "incredble": "incredible",
    "infomation": "information",
    "insted": "instead",
    "intead": "instead",
    "invincable": "invincible",
    "invincble": "invincible",
    "knigth": "knight",
    "languge": "language",
    "legedary": "legendary",
    "legndary": "legendary",
    "ligth": "light",
    "lighning": "lightning",
    "lightining": "lightning",
    "machien": "machine",
    "machne": "machine",
    "magicial": "magical",
    "memroy": "memory",
    "mesage": "message",
    "messge": "message",
    "mision": "mission",
    "misson": "mission",
    "monser": "monster",
    "monter": "monster",
    "mistery": "mystery",
    "misterious": "mysterious",
    "mysterous": "mysterious",
    "natrual": "natural",
    "neigbor": "neighbor",
    "nighmare": "nightmare",
    "opponet": "opponent",
    "oponent": "opponent",
    "orginal": "original",
    "origianl": "original",
    "peopel": "people",
    "poeple": "people",
    "perfom": "perform",
    "perfomed": "performed",
    "phyiscal": "physical",
    "pysical": "physical",
    "poision": "poison",
    "posion": "poison",
    "pwoer": "power",
    "powre": "power",
    "preapre": "prepare",
    "prepair": "prepare",
    "probelm": "problem",
    "problm": "problem",
    "proctect": "protect",
    "proect": "protect",
    "pursit": "pursuit",
    "quesiton": "question",
    "queston": "question",
    "recovey": "recovery",
    "recvoer": "recover",
    "seach": "search",
    "serach": "search",
    "secert": "secret",
    "sceret": "secret",
    "seious": "serious",
    "serous": "serious",
    "shoud": "should",
    "situtation": "situation",
    "situaton": "situation",
    "solider": "soldier",
    "soliders": "soldiers",
    "somehwere": "somewhere",
    "somewere": "somewhere",
    "speach": "speech",
    "poweful": "powerful",
    "stroy": "story",
    "suden": "sudden",
    "suround": "surround",
    "surounded": "surrounded",
    "survial": "survival",
    "suvive": "survive",
    "sytem": "system",
    "systme": "system",
    "tagret": "target",
    "traget": "target",
    "tecnique": "technique",
    "techinque": "technique",
    "techniqe": "technique",
    "teritory": "territory",
    "therfore": "therefore",
    "thnk": "think",
    "thikn": "think",
    "thougth": "thought",
    "thoght": "thought",
    "tougth": "tough",
    "trianing": "training",
    "traning": "training",
    "trasform": "transform",
    "troube": "trouble",
    "trobule": "trouble",
    "undestand": "understand",
    "understad": "understand",
    "univerce": "universe",
    "univese": "universe",
    "unleas": "unleash",
    "usless": "useless",
    "vamprie": "vampire",
    "vengance": "vengeance",
    "vengeace": "vengeance",
    "vicotry": "victory",
    "vicory": "victory",
    "waepon": "weapon",
    "wepon": "weapon",
    "wepons": "weapons",
    "warroir": "warrior",
    "warior": "warrior",
    "weaknes": "weakness",
    "weakenss": "weakness",
    "weild": "wield",
    "weilds": "wields",
    "welcom": "welcome",
    "welocme": "welcome",
    "wrold": "world",
    "wolrd": "world",
    "wrost": "worst",
    "writting": "writing",
    "youself": "yourself",
    "yourslef": "yourself",
    "zombe": "zombie",
    "zombes": "zombies",
}

WORD_PAT = re.compile(r"\b(" + "|".join(re.escape(k) for k in WORD_TYPOS) + r")\b(?!@)", re.IGNORECASE)
ARTICLE_PAT = re.compile(r"\b(a)\s+(attack|enemy|action)\b", re.IGNORECASE)
DUP_WORD_PAT = re.compile(r"\b(the|to|a|an|is|in|of|and|you|it|for|we|be|on)\s+\1\b(?!@)", re.IGNORECASE)


def _match_case(orig: str, repl: str) -> str:
    if orig.isupper():
        return repl.upper()
    if orig[0].isupper():
        return repl[0].upper() + repl[1:]
    return repl


def polish_string(orig: str) -> str | None:
    """Return a polished version of `orig` fitting within `len(orig)` bytes, or None if unchanged."""
    # Skip developer/system log strings (e.g. NGYSTM:CANT ALLOCATION)
    if "NGYSTM:" in orig or orig.startswith("cdrom0:") or orig.startswith("host0:"):
        return None

    buf_len = len(orig)
    stripped = orig.rstrip(" ")
    new = stripped

    # 1. Curated phrase fixes
    for old_p, new_p in CURATED_PHRASES:
        if old_p in new:
            new = new.replace(old_p, new_p)

    # 2. Safe spelling typo fixes (never match mid-word wraps before '@')
    def _word_sub(m: re.Match) -> str:
        w = m.group(1)
        return _match_case(w, WORD_TYPOS[w.lower()])

    new = WORD_PAT.sub(_word_sub, new)

    # 3. Broken indefinite articles ('a attack' -> 'an attack', 'a enemy' -> 'an enemy')
    new = ARTICLE_PAT.sub(lambda m: ("An " if m.group(1)[0].isupper() else "an ") + m.group(2), new)

    # 4. Accidental duplicate words (e.g. 'the the', 'is is', 'we we')
    new = DUP_WORD_PAT.sub(lambda m: m.group(1), new)

    if new == stripped:
        return None

    # Must fit cleanly in the original string's byte length!
    if len(new) > buf_len:
        return None

    # Preserve exact byte length using trailing spaces (matching TransGen's buffer padding)
    return new + (" " * (buf_len - len(new)))


def build_text_patches(iso_path: Path) -> tuple[list[tuple[int, bytes, str, str, str]], dict[str, int]]:
    """Return (writes, stats) across SLPS_255.05, DATA/STATIC.FAC, and DATA/LOGICBIN.FAC.

    Each write is (abs_iso_offset, new_bytes, file_tag, orig_preview, new_preview).
    """
    img = disc_mod.Image(str(iso_path))
    try:
        targets = []
        for path in ("SLPS_255.05", "DATA/STATIC.FAC", "DATA/LOGICBIN.FAC"):
            e = img.find(path)
            if not e:
                raise RuntimeError(f"Could not locate {path} in {iso_path}")
            targets.append((path, e[2] * disc_mod.SECTOR, e[3]))
    finally:
        img.file.close()

    writes: list[tuple[int, bytes, str, str, str]] = []
    stats: dict[str, int] = Counter()

    with open(iso_path, "rb") as f:
        for tag, base_off, size in targets:
            f.seek(base_off)
            data = f.read(size)
            i, n = 0, len(data)
            while i < n:
                if 0x20 <= data[i] <= 0x7E:
                    st = i
                    while i < n and (0x20 <= data[i] <= 0x7E or data[i] in (0x0A, 0x0D)):
                        i += 1
                    if i - st >= 6 and i < n and data[i] == 0:
                        orig = data[st:i].decode("ascii")
                        if (" " in orig or orig.startswith("Sucess") or orig.startswith("Na,e:")) and any(
                            c.isalpha() for c in orig
                        ):
                            polished = polish_string(orig)
                            if polished is not None and polished != orig:
                                writes.append((base_off + st, polished.encode("ascii"), tag, orig.strip(), polished.strip()))
                                stats[tag] += 1
                i += 1

    return writes, dict(stats)


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit English dialogue, menus, skills, and bios in Namco x Capcom.")
    parser.add_argument("--iso", type=Path, default=ROOT / "games" / "nxc" / "disc.iso")
    parser.add_argument("--audit", action="store_true", help="Print every proposed polish fix without modifying ISO")
    args = parser.parse_args()

    writes, stats = build_text_patches(args.iso)
    print(f"Total length-safe English polish fixes: {len(writes)} -> {stats}")
    if args.audit:
        for off, _b, tag, old_s, new_s in writes:
            print(f"  [{tag:17s} 0x{off:08X}] {old_s!r}  ==>  {new_s!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
