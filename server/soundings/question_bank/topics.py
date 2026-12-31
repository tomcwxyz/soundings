"""Sort questions into topics, to show which kinds of data are missing.

Topics share their keys and names with the themes organisations use when they
share an observation (soundings/seed/themes.py), plus a few that questions need
and observations don't.

As with grouping, no model is involved. A question goes to the topic with most
matching words below, so anyone can check why it's there. Add a word here if
questions land in the wrong place.
"""

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from soundings.question_bank.grouping import UNMET_STATUSES, BankedQuestion, QuestionGroup
from soundings.seed.themes import THEMES

OTHER = "other"

LABELS: dict[str, str] = {
    **{key: label for key, label, _ in THEMES},
    "money": "Income & Poverty",
    "population": "Population",
    "transport": "Transport",
    "disability_care": "Disability & Care",
    "children_families": "Children & Families",
    "local_support": "Local Organisations & Funding",
    OTHER: "Other Topics",
}

# A phrase counts for each of its words, so "mental health" beats "health".
# "*" matches any ending. If two topics match equally, the first listed wins, so
# specific topics come before broad ones, and what a question is about comes
# before who: "children in poverty" is about poverty.
WORDS: dict[str, str] = {
    "mental_health": (
        "mental health, mental illness, mental wellbeing, wellbeing, depress*, anxiety, "
        "anxious, suicid*, self harm, self-harm, counselling, camhs, psychiatr*, eating "
        "disorder*"
    ),
    "food_insecurity": (
        "food, food bank*, foodbank*, food poverty, food insecurity, hungry, hunger, free "
        "school meal*, supermarket*, groceries, meals"
    ),
    "debt": (
        "debt*, payday, credit union*, loan*, borrowing, arrears, bankrupt*, insolven*, bank "
        "account*, bank branch*, cash machine*, unbanked"
    ),
    "immigration_asylum": (
        "immigra*, migrant*, migration, asylum, asylum seeker*, refugee*, ukrainian*, visa*, "
        "esol, english as a second language, right to remain, no recourse"
    ),
    "digital_exclusion": (
        "digital*, broadband, internet, online, wifi, wi-fi, mobile signal, mobile coverage, "
        "4g, 5g, laptop*, smartphone*"
    ),
    "social_isolation": (
        "lonel*, isolat*, social isolation, live alone, living alone, befriend*, community "
        "connection*, belonging"
    ),
    "disability_care": (
        "disab*, deaf*, blind, wheelchair*, accessible, carer*, unpaid care*, social care, care "
        "home*, home care, autis*, adhd, neurodiver*, dementia, special educational needs, send"
    ),
    "transport": (
        "transport, public transport, travel, travelling, bus, buses, bus service*, train, "
        "trains, rail*, tram*, station*, road*, traffic, cycl*, cycle lane*, cycle path*, "
        "walking, car, cars, commut*, parking, congestion, potholes"
    ),
    "housing": (
        "hous*, homes, empty home*, empty propert*, propert*, warm homes, own home, first home, "
        "homeless*, temporary accommodation, rough sleep*, rent*, rented, tenan*, landlord*, "
        "sleep* rough, mortgage*, evict*, overcrowd*, damp, mould, council house*, flats"
    ),
    "crime": (
        "crim*, police*, burglar*, theft*, robber*, violen*, violent crime, knife, stabbing*, "
        "gang*, antisocial, anti social behaviour, anti-social behaviour, domestic abuse, "
        "domestic violence, safe, safer, safety, fraud, drug dealing, hate crime*"
    ),
    "climate_environment": (
        "climate, river*, beach*, bathing water, climate change, environment*, air quality, air "
        "pollution, pollut*, flood*, green space*, greenspace*, park, parks, garden*, tree*, "
        "woodland*, wildlife, biodiversity, nature, carbon, emission*, recycl*, waste, energy, "
        "energy efficien*, heat pump*, solar, renewable*, litter, fly tipping, sewage"
    ),
    "education": (
        "educat*, school*, pupil*, student*, teacher*, gcse*, a level*, exam*, ofsted, "
        "colleges, college*, universit*, qualification*, literacy, can't read, can't write, "
        "numeracy, reading levels, skills, apprentice*, absence, truan*, exclusions"
    ),
    "money": (
        "poverty, child poverty, fuel poverty, poor, poorest, depriv*, income*, low income*, "
        "earning*, wage*, pay, salar*, benefit*, pip, personal independence payment*, "
        "sanction*, claimant*, claiming, warm space*, warm hub*, heating bill*, universal "
        "credit, pension credit, cost of living, inequalit*, wealth*, afford*"
    ),
    "employment": (
        "employ*, unemploy*, job, jobs, work, workers, working, workforce, labour market, out "
        "of work, zero hours, compan*, business*, high street*, shops, econom*, industr*, "
        "vacanc*, neet*"
    ),
    "health": (
        "health*, life expectancy, hospital*, ambulance*, a&e, long covid, covid*, nurse, "
        "nurses, swim*, gp, gps, doctor*, dentist*, dental, nhs, pharmac*, waiting list*, "
        "waiting time*, illness*, disease*, cancer, diabet*, obes*, smok*, vap*, alcohol*, "
        "drug*, drug use, vaccin*, maternity, death*, mortality, exercise, sport*, physical "
        "activity, active, inactive"
    ),
    "local_support": (
        "charit*, voluntary, volunteer*, community group*, community organisation*, community "
        "activit*, community event*, social enterprise*, organisation*, grant*, fund*, donat*, "
        "community centre*, village hall*, librar*, support service*, legal advice, advice "
        "service*, faith group*"
    ),
    "children_families": (
        "childcare, child care, nurser*, early years, children, child, baby, babies, young "
        "people, youth, youth club*, youth work, youth worker*, youth service*, kids, toddler*, "
        "mums, dads, mothers, fathers, playground*, teenager*, famil*, lone parent*, single "
        "parent*, parents, fostering, looked after children, children in care, children's "
        "centre*, family hub*"
    ),
    "population": (
        "population*, demograph*, ethnic*, gypsy, gypsies, roma, traveller*, age, ageing, "
        "aging, older, pensioner*, veteran*, elderly, over 65*, household*, birth rate*, "
        "births, density, language*, religio*, census, gender, live, lives, residents"
    ),
}


def _pattern(words: str) -> list[tuple[re.Pattern[str], int]]:
    terms = [term.strip() for term in words.split(",")]
    return [
        (
            re.compile(rf"\b{re.escape(term).replace(re.escape('*'), '[a-z]*')}\b"),
            len(term.split()),
        )
        for term in terms
    ]


_PATTERNS = {topic: _pattern(words) for topic, words in WORDS.items()}


def topic_of(text: str, places: Iterable[str] = ()) -> str:
    """The topic a question matches best. Its places don't count: Bath isn't plumbing."""
    text = text.casefold().replace("\u2019", "'")
    for place in places:
        text = re.sub(rf"\b{re.escape(place.casefold())}\b", " ", text)
    scores = {
        topic: sum(size for pattern, size in patterns if pattern.search(text))
        for topic, patterns in _PATTERNS.items()
    }
    best = max(scores, key=lambda topic: scores[topic])  # The first, if there's a tie.
    return best if scores[best] else OTHER


def group_topic(group: QuestionGroup) -> str:
    """The topic most of a group's wordings match, so similar questions stay together."""
    votes = Counter(topic_of(q.text, q.places) for q in group.members)
    if len(votes) > 1:
        del votes[OTHER]
    return votes.most_common(1)[0][0]


@dataclass
class TopicGap:
    """The questions on one topic that the data couldn't fully answer."""

    key: str
    groups: list[QuestionGroup]

    @property
    def label(self) -> str:
        return LABELS[self.key]

    @property
    def _unanswered(self) -> list[BankedQuestion]:
        return [q for g in self.groups for q in g.members if q.status in UNMET_STATUSES]

    @property
    def people(self) -> int:
        """Each person once, however many questions they asked on this topic."""
        return len({q.asker for q in self._unanswered})

    @property
    def places(self) -> frozenset[str]:
        return frozenset(place for q in self._unanswered for place in q.places)


def gaps_by_topic(ranked: Iterable[QuestionGroup]) -> list[TopicGap]:
    """Split ranked unanswered questions by topic, the one affecting most people first.

    Questions keep their order. Those that fit no topic come last.
    """
    topics: dict[str, TopicGap] = {}
    for group in ranked:
        key = group_topic(group)
        topics.setdefault(key, TopicGap(key, [])).groups.append(group)
    return sorted(
        topics.values(), key=lambda t: (t.key == OTHER, -t.people, -len(t.places), t.label)
    )
