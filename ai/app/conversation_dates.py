"""Small deterministic English/German date resolver; no model-generated calendar math."""

import re
from contextvars import ContextVar
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")
turn_date: ContextVar[str | None] = ContextVar("turn_date", default=None)
booking_messages: ContextVar[tuple[tuple[str, str], ...]] = ContextVar("booking_messages", default=())
WEEKDAYS = {
    name: index for names in (
        ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"),
        ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"),
    ) for index, name in enumerate(names)
}
DAY_OFFSETS = {"today": 0, "heute": 0, "tomorrow": 1, "tommorw": 1, "morgen": 1}
RELATIVE_DAY = r"\b(?:" + "|".join(DAY_OFFSETS) + r")\b"
DATE_PATTERN = re.compile(
    r"\b(?:(?:next|nächsten|nächste)\s+)?(?:" + "|".join(WEEKDAYS) +
    r")(?:\s+(?:next week|nächste woche))?\b|" + RELATIVE_DAY,
    re.IGNORECASE,
)


def resolve_relative_date(text: str, now: datetime | None = None) -> str | None:
    matches = list(DATE_PATTERN.finditer(text))
    # Multiple dates and explicit dates need clarification, not an arbitrary choice.
    if len(matches) != 1 or re.search(
        r"\b\d{4}\b|\b(?:last|previous|not|day after|übermorgen|letzten|nicht)\b", text, re.IGNORECASE,
    ):
        return None
    current = now if now is not None else datetime.now(BERLIN)
    if current.utcoffset() is None:
        raise ValueError("An aware current time is required.")
    today = current.astimezone(BERLIN).date()
    phrase = matches[0].group().casefold()
    if phrase in DAY_OFFSETS:
        return (today + timedelta(days=DAY_OFFSETS[phrase])).isoformat()
    weekday = next(index for name, index in WEEKDAYS.items() if re.search(rf"\b{name}\b", phrase))
    if "next week" in phrase or "nächste woche" in phrase:
        days = 7 - today.weekday() + weekday
    else:
        # A bare/next weekday is the next occurrence strictly after today.
        days = (weekday - today.weekday()) % 7 or 7
    return (today + timedelta(days=days)).isoformat()


def is_date_followup(message: str, history) -> bool:
    # Full-match only: adding unrelated text or instructions never bypasses scope.
    fragment = message.strip().casefold().strip(".!? ")
    fragment = re.sub(r"\s+(?:at|um)\s+\d{1,2}(?::\d{2})?(?:\s*uhr)?$", "", fragment)
    if not DATE_PATTERN.fullmatch(fragment):
        return False
    return any(item.role == "user" and re.search(
        r"\b(doctor|appointment|availability|specialist|pediatrician|arzt|ärztin|termin|kinderarzt)\b",
        item.content, re.IGNORECASE,
    ) for item in history[-8:])


def resolve_turn_date(messages, now: datetime | None = None) -> str | None:
    """Use the booking calendar rules for availability, without selecting a doctor."""
    now = now or datetime.now(BERLIN)
    _, date, clock = booking_selection(messages[-1:], (), now)
    if clock and not date:
        # A time selection can refer to a date in an earlier patient message.
        _, date, _ = booking_selection(messages, (), now)
    return date


def booking_selection(messages, doctors, now):
    """Recover explicit choices only; unknown/ambiguous choices require clarification.

    Assistant names provide references only after matching the current directory.
    Dates/times come only from user messages. No cross-request state is stored.
    """
    slug = date = clock = None
    explicit_doctor = False
    today = now.astimezone(BERLIN).date()
    months = {name: index for names in (
        "january february march april may june july august september october november december",
        "januar februar märz april mai juni juli august september oktober november dezember",
    ) for index, name in enumerate(names.split(), start=1)}
    month_pattern = "|".join(months)
    for role, message in messages:
        text = " ".join(message.casefold().split())
        named = [doctor.slug for doctor in doctors if
                 re.search(r"(?<!\w)" + re.escape(" ".join(f"{doctor.firstName} {doctor.lastName}".casefold().split())) + r"(?!\w)", text)
                 or (doctor.slug and re.search(r"(?<!\w)" + re.escape(doctor.slug) + r"(?!\w)", text))]
        if role == "assistant":
            if not explicit_doctor and (named or re.search(r"\bdr\.?\s", text)):
                slug = named[0] if len(named) == 1 else None
            continue  # Never inherit assistant-written times or availability facts.
        reference = bool(re.search(r"\b(her|him|that doctor|the specialist|diese ärztin|dieser arzt)\b", text))
        if named:
            slug = named[0] if len(named) == 1 else None
            explicit_doctor = True
        elif not reference and re.search(r"\b(?:dr\.?|doctor|arzt|ärztin)\s+\w+", text):
            # Only repair a single-name reference to the established doctor.
            # A trailing surname or multiple doctor references must be clarified.
            mentions = re.findall(r"\b(?:dr\.?|doctor|arzt|ärztin)\s+([^\W\d_]+)", text)
            short_name = re.search(
                r"\b(?:dr\.?|doctor|arzt|ärztin)\s+([^\W\d_]+)"
                rf"(?=\s+{RELATIVE_DAY}|\s*[.!?]*$)", text,
            )
            candidates = []
            if slug and len(mentions) == 1 and short_name:
                name = short_name[1]
                if len(name) >= 5:
                    candidates = [doctor.slug for doctor in doctors if any(
                        len(part.casefold()) == len(name)
                        and sum(a != b for a, b in zip(part.casefold(), name)) <= 1
                        for part in (doctor.firstName, doctor.lastName)
                    )]
            named = candidates if candidates == [slug] else []
            slug = named[0] if named else None
            explicit_doctor = True
        dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text)
        yearless = False
        calendar_dates = re.findall(r"(?<!\d\.)\b(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?\b(?!\.\d)", text)
        for month, day, year in re.findall(
            rf"\b({month_pattern})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b"
            r"(?!:\d|\s*(?:am|pm|uhr)\b)(?:,?\s+(\d{4})\b)?", text,
        ):
            calendar_dates.append((day, months[month], year))
        for day, month, year in re.findall(rf"\b(\d{{1,2}})(?:st|nd|rd|th|\.)?\s+({month_pattern})\b(?:[,]?\s+(\d{{4}})\b)?", text):
            calendar_dates.append((day, months[month], year))
        for day, month, year in calendar_dates:
            if not year:
                yearless = True
                # Choose the next occurrence before checking weekday and relative hints.
                if (int(month), int(day)) < (today.month, today.day) and not re.search(
                    r"\b(?:dieses jahr|this year|letzten|last|previous)\b", text,
                ):
                    year = str(today.year + 1)
            dates.append(f"{year or today.year}-{int(month):02d}-{int(day):02d}")
        mentions_date = bool(dates or DATE_PATTERN.search(text) or re.search(rf"\b({month_pattern}|week|woche)\b|\b\d{{1,2}}[./]\d{{1,2}}", text))
        if mentions_date:
            explicit_hint = re.search(rf"\b({month_pattern})\b|\b\d{{1,2}}[./]\d{{1,2}}", text)
            date = dates[0] if len(dates) == 1 else resolve_relative_date(text, now) if not dates and not explicit_hint else None
            try:
                if date:
                    parsed_date = datetime.strptime(date, "%Y-%m-%d").date()
                    if dates and any(resolve_relative_date(hint, now) != date
                                     for hint in re.findall(RELATIVE_DAY, text)):
                        raise ValueError("Relative and calendar dates disagree.")
                    weekdays = [index for name, index in WEEKDAYS.items()
                                if re.search(rf"\b{name}\b", text)]
                    if (yearless and parsed_date < today) or any(day != parsed_date.weekday() for day in weekdays):
                        raise ValueError("Clarify the year or conflicting weekday.")
            except ValueError:
                date = None
            if date is None:
                clock = None
        times = list(re.finditer(
            r"\b(?:(?:at|um)\s+)?(\d{1,2})(?::([0-5]\d))?\s*(am|pm|uhr)?\b", text,
        ))
        times = [match for match in times if match.group(2) or match.group(3)
                 or re.match(r"(?:at|um)\s", match.group())]
        # A stated conflict and its explicit replacement are not two alternatives.
        if len(times) == 2:
            between = text[times[0].end():times[1].start()]
            if re.search(r"\b(?:(?:change|switch|move) (?:it |that )?to|instead|stattdessen)\s*$", between):
                times = times[1:]
        if slug and (reference or times):
            explicit_doctor = True  # User adopted this reference; later prose cannot switch it.
        if times:
            clock = None
            if len(times) == 1:
                hour, minute, period = int(times[0][1]), int(times[0][2] or 0), times[0][3]
                if period in ("am", "pm") and 1 <= hour <= 12:
                    clock = f"{hour % 12 + (12 if period == 'pm' else 0):02d}:{minute:02d}"
                elif (times[0][2] or period == "uhr") and hour < 24:
                    clock = f"{hour:02d}:{minute:02d}"
        elif re.search(r"\b(time|zeit|noon|midnight|morning|afternoon|evening)\b", text):
            clock = None
        if re.search(r"\b(not|nicht|or|oder)\b", text) and (times or mentions_date or named):
            # Do not guess which alternative/negated choice was intended.
            slug = None if named else slug
            date = None if mentions_date else date
            clock = None if times else clock
        if re.search(r"\b(utc|gmt|[ecmp][sd]t)\b|t\d{2}:\d{2}", text):
            clock = None  # Only unambiguous Berlin wall-time requests here.
        if times and re.search(r"\b(don['’]t|before|after|between|earlier|later|vor|nach|zwischen)\b", text):
            clock = None
        # Allow only the stated minute of a preference. Fresh validation must
        # match it exactly, never choose a nearby slot for an approximate request.
        if times and re.search(r"\b(around|about|gegen)\b", text) and not (
            times[0].group(2) and re.search(r"\b(prefer|lieber|bevorzuge)\b", text)
        ):
            clock = None
        # Match the entire continuation, never a booking keyword inside a correction.
        continuation = all((slug, date, clock)) and re.fullmatch(
            r"(?:(?:yes|yeah|ok(?:ay)?),?\s+)?(?:i\s+)?"
            r"(?:(?:w(?:an|na)t|would like)\s+to\s+)?"
            r"(?:bo{2,3}k|confirm|prepare)\s+(?:it|that appointment|the appointment)"
            r"(?:\s+please)?", text.strip(".!? "),
        )
        if not (named or reference or mentions_date or times or continuation) and text.strip(".!? ") not in {
            "yes", "yeah", "yes please", "yeah i confirm", "i confirm", "confirm",
            "ja", "ja bitte", "okay", "ok", "please", "go ahead", "book it",
            "prepare it", "please prepare it", "that works", "sounds good", "thanks", "danke",
        }:
            # Unsupported corrections must not leave an earlier selection bookable.
            slug = date = clock = None
            explicit_doctor = False
    return slug, date, clock
