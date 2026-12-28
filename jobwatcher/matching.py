"""Which titles and locations count. Pure functions, no I/O."""
import re

I = re.IGNORECASE
INTERN = re.compile(r"\b(interns?|internships?|co-?ops?)\b", I)

_FULL = r"full[\s-]?stack"
_FRONT = r"front[\s-]?end"
SOFTWARE = re.compile(
    r"\bsoftware\s+(?:\w+\s+)?(?:develop(?:er|ers|ment)|engineer(?:s|ing)?)\b"
    r"|\bsoftware\s+(?:interns?|internships?|co-?ops?)\b"
    r"|\b(?:engineering|developer)\s+(?:interns?|internships?|co-?ops?)\s*[-–,:(]\s*software\b"
    r"|\b(?:mobile|ios|android|java|python|applications?|apps?|systems?)\s+develop(?:er|ment)\b"
    r"|\b(?:swe|sde)\b|\bback[\s-]?end\b|\b" + _FULL + r"\b", I)
WEB = re.compile(
    r"\bweb(?:site)?\s+(?:\w+\s+)?(?:develop(?:er|ment)|engineer(?:ing)?|applications?|apps?|design(?:er)?)\b"
    r"|\bweb\s+(?:interns?|co-?ops?)\b|\bui\s+(?:develop|engineer)"
    r"|\b" + _FRONT + r"\b|\b" + _FULL + r"\b", I)
QA = re.compile(
    r"\bqa\b|\bquality assurance\b|\bsdet\b|\bsoftware\s+(?:\w+\s+){0,2}(?:test(?:er|ing)?|quality)\b"
    r"|\bin test\b|\btest automation\b|\bautomation test", I)
DATA = re.compile(
    r"\bdata\b\s*(?:(?:\w+|[&/,+-])\s*){0,2}?\b(?:analysts?|analytics?|analysis|scien(?:ce|tist)s?|engineer(?:s|ing)?)\b"
    r"|\bdata\s+(?:interns?|internships?|co-?ops?)\b|\bbusiness intelligence\b", I)
IT = re.compile(r"\bIT\b")  # deliberately case-sensitive
IT_WORDS = re.compile(
    r"\binformation technology\b|\bhelp\s?desk\b|\bservice desk\b"
    r"|\b(?:technical|desktop|tech) support\b|\bsys(?:tems?)?\s?admin(?:istrat(?:or|ion))?\b", I)

EMBEDDED = re.compile(r"\b(?:embedded|firmware|fpga)\b", I)
PHYSICAL = re.compile(
    r"\b(?:hardware|mechanical|manufactur\w*|electrical|materials?|food|pharma\w*|clinical"
    r"|lab(?:oratory)?|construction|supplier|production|plant)\b", I)
DATA_CENTER = re.compile(r"\bdata\s?cent(?:er|re)s?\b", I)


def is_internship(title):
    return bool(INTERN.search(title))


def _has_word(word, title):
    return re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", title, I) is not None


def roles_for(title, enabled=None, include=(), exclude=()):
    """Role tags for a title; an empty list means no match."""
    if not is_internship(title) or any(_has_word(w, title) for w in exclude):
        return []
    text = DATA_CENTER.sub("datacenter", title)
    found = []
    if not EMBEDDED.search(text):
        if SOFTWARE.search(text):
            found.append("software")
        if WEB.search(text):
            found.append("web")
    if QA.search(text) and (re.search(r"\bsoftware\b", text, I) or not PHYSICAL.search(text)):
        found.append("qa")
    if DATA.search(text):
        found.append("data")
    if IT.search(text) or IT_WORDS.search(text):
        found.append("it")
    if enabled is not None:
        found = [r for r in found if r in enabled]
    if any(_has_word(w, title) for w in include):
        found.append("custom")
    return found


_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
    "PR": "Puerto Rico",
}
_CODE = re.compile(r",\s*(?:%s)\b(?!\s*,\s*(?!US)\w)" % "|".join(_STATES))
_US = re.compile(r"\b(?:USA?|NYC|SF|United States)\b|\bU\.S\.|\bD\.C\.|^LA$|\bBay Area\b")
_NAMES = re.compile(r"\b(?:%s)\b" % "|".join(_STATES.values()), I)
_FOREIGN = re.compile(
    r"\b(?:Canada|UK|United Kingdom|England|Scotland|Wales|Ireland|India|China|Hong Kong|Taiwan"
    r"|Japan|Korea|Singapore|Germany|France|Spain|Italy|Portugal|Netherlands|Belgium|Switzerland"
    r"|Austria|Poland|Romania|Hungary|Czech\w*|Sweden|Norway|Denmark|Finland|Estonia|Latvia"
    r"|Lithuania|Greece|Turkey|T[uü]rkiye|Israel|UAE|United Arab Emirates|Saudi Arabia|Qatar"
    r"|Egypt|South Africa|Nigeria|Kenya|Australia|New Zealand|Brazil|Mexico|Argentina|Chile"
    r"|Colombia|Costa Rica|Peru|Philippines|Vietnam|Thailand|Malaysia|Indonesia|Pakistan"
    r"|Bangladesh|Sri Lanka|Ukraine|Serbia|Bulgaria|Croatia|Luxembourg|Europe|EMEA|APAC"
    r"|International)\b", I)
_FOREIGN_CITY = re.compile(
    r"^(?:Toronto|Montr[eé]al|Vancouver|Ottawa|Calgary|Waterloo|London|Dublin|Paris|Berlin"
    r"|Munich|Amsterdam|Zurich|Bangalore|Bengaluru|Hyderabad|Pune|Mumbai|Tokyo|Seoul|Shanghai"
    r"|Beijing|Sydney|Tel Aviv)\b|,\s*(?:ON|QC|BC|AB|NS|MB|SK|NB)\b", I)


def classify_location(loc):
    """'us', 'remote' (country not stated), 'foreign' or 'unknown'."""
    if _CODE.search(loc) or _US.search(loc):
        return "us"
    if _FOREIGN.search(re.sub(r"New Mexico", "", loc, flags=I)):
        return "foreign"
    if _NAMES.search(loc):
        return "us"
    if _FOREIGN_CITY.search(loc):
        return "foreign"
    if re.search(r"\bremote\b", loc, I):
        return "remote"
    return "unknown"


def location_info(locations):
    """(keep, remote, label). Dropped only when every location is outside the US."""
    kinds = [classify_location(l) for l in locations] or ["unknown"]
    keep = any(k != "foreign" for k in kinds)
    remote = any(k != "foreign" and re.search(r"\bremote\b", l, I)
                 for k, l in zip(kinds, locations))
    label = ""
    if keep and "us" not in kinds:
        label = "Country not stated" if "remote" in kinds else "Location unclear"
    return keep, remote, label
