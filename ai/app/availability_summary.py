"""Deterministic availability prose; never derive times from model output."""

from app.availability_schemas import AvailabilityResult
from app.schemas import DoctorSearchResponse


def summarize_availability(
    results: list[AvailabilityResult], searches: list[DoctorSearchResponse],
) -> str:
    names = {doctor.slug: doctor.full_name for search in searches for doctor in search.doctors}
    summaries = []
    for result in results:
        name = result.doctor_name or names.get(result.doctor_slug)
        doctor = f"Dr. {name}" if name else f"Doctor ({result.doctor_slug})"
        if result.status == "doctor_not_found":
            summary = f"{doctor}: doctor not found in the active directory."
        elif result.mode == "month":
            if not result.month:
                raise ValueError("Missing availability month.")
            count = sum(day.available for day in result.days)
            unit = "date" if count == 1 else "dates"
            summary = (
                f"{doctor} — {result.month}: {count} available {unit}."
                if count else f"{doctor} — {result.month}: no available dates returned."
            )
        elif result.slots:
            if not result.date or result.total_slots < len(result.slots) or result.status != "available":
                raise ValueError("Inconsistent availability result.")
            unit = "start time" if result.total_slots == 1 else "start times"
            summary = f"{doctor} — {result.date}: {result.total_slots} available appointment {unit}."
        else:
            if result.total_slots != 0 or result.status == "available":
                raise ValueError("Inconsistent empty availability result.")
            if result.date:
                summary = f"{doctor} — {result.date}: no available appointment start times returned."
            elif result.mode == "next" and result.search_window_days:
                summary = f"{doctor}: no available appointment start times returned within the {result.search_window_days}-day search window."
            else:
                raise ValueError("Missing availability period.")
        if result.status != "doctor_not_found" and result.accepting_new_patients is False:
            summary += " Not accepting new patients."
        summaries.append(summary)
    return "\n".join(summaries)
