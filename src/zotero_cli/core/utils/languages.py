"""How each source names a language (Issue #799).

A `QuerySpec` carries ISO 639-1 codes (`en`). The sources write them three ways: the English name
(`English`, ERIC and zbMATH), its lower-case form (`english[la]`, PubMed) and the three-letter
ISO 639-2/B code (`eng`, Europe PMC; `por`, VuFind). A language not in these tables is one no
source of ours has a word for, so a provider that maps through them leaves the limit out (with
`strict_limits`, it raises) instead of guessing."""

from typing import Dict, Mapping

# (ISO 639-1, ISO 639-2/B, English name)
_LANGUAGES = [
    ("en", "eng", "English"),
    ("pt", "por", "Portuguese"),
    ("es", "spa", "Spanish"),
    ("fr", "fre", "French"),
    ("de", "ger", "German"),
    ("it", "ita", "Italian"),
    ("nl", "dut", "Dutch"),
    ("ru", "rus", "Russian"),
    ("zh", "chi", "Chinese"),
    ("ja", "jpn", "Japanese"),
    ("ko", "kor", "Korean"),
    ("ar", "ara", "Arabic"),
    ("hi", "hin", "Hindi"),
    ("tr", "tur", "Turkish"),
    ("pl", "pol", "Polish"),
    ("sv", "swe", "Swedish"),
    ("da", "dan", "Danish"),
    ("no", "nor", "Norwegian"),
    ("fi", "fin", "Finnish"),
    ("cs", "cze", "Czech"),
    ("el", "gre", "Greek"),
    ("he", "heb", "Hebrew"),
    ("hu", "hun", "Hungarian"),
    ("id", "ind", "Indonesian"),
    ("ro", "rum", "Romanian"),
    ("uk", "ukr", "Ukrainian"),
    ("vi", "vie", "Vietnamese"),
    ("th", "tha", "Thai"),
    ("fa", "per", "Persian"),
    ("bg", "bul", "Bulgarian"),
    ("hr", "hrv", "Croatian"),
    ("sr", "srp", "Serbian"),
    ("sk", "slo", "Slovak"),
    ("sl", "slv", "Slovenian"),
    ("ca", "cat", "Catalan"),
    ("la", "lat", "Latin"),
]

ISO3_BIBLIOGRAPHIC: Mapping[str, str] = {one: three for one, three, _ in _LANGUAGES}
ENGLISH_NAME: Mapping[str, str] = {one: name for one, _, name in _LANGUAGES}
LOWER_NAME: Dict[str, str] = {one: name.lower() for one, _, name in _LANGUAGES}
