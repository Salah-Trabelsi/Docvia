import { CalendarDays } from "lucide-react";
import type { ChatAvailability } from "@/api/chat";
import { formatChatDate, type ChatLanguage } from "../utils/chatLocalization";

export function ChatAvailabilityCard({
  availability,
  doctorName,
  language,
}: {
  availability: ChatAvailability;
  doctorName?: string;
  language: ChatLanguage;
}) {
  const de = language === "de";
  const monthly = availability.mode === "month";
  const notFound = availability.status === "doctor_not_found";
  const availableDays = availability.days.filter((day) => day.available).length;
  const count = monthly ? availableDays : availability.total_slots;
  const dates = de
    ? ["verfügbarer Tag", "verfügbare Tage"]
    : ["available date", "available dates"];
  const slots = de
    ? ["freier Termin", "freie Termine"]
    : ["available slot", "available slots"];
  const countLabel = (monthly ? dates : slots)[count === 1 ? 0 : 1];
  const windowDays = availability.search_window_days ?? 30;
  const timeZones = [
    ...new Set(
      availability.slots
        .map((slot) => slot.berlin_start.split(" ")[1])
        .filter(Boolean),
    ),
  ].join("/");

  return (
    <article className="mt-3 min-w-0 space-y-2 bg-card">
      <div className="flex items-start gap-2">
        <CalendarDays
          aria-hidden="true"
          className="mt-0.5 size-5 shrink-0 text-brand-foreground"
        />
        <div className="min-w-0 [overflow-wrap:anywhere]">
          <h3 className="text-sm font-semibold">
            {doctorName
              ? `Dr. ${doctorName}`
              : `${de ? "Arztprofil" : "Doctor"}: ${availability.doctor_slug}`}
          </h3>
          <p className="text-xs text-muted-foreground">
            {availability.mode === "next"
              ? de
                ? "Nächste freie Termine"
                : "Next availability"
              : de
                ? "Verfügbare Termine"
                : "Availability"}
            {!notFound && ` · ${count} ${countLabel}`}
          </p>
          <p className="text-xs text-muted-foreground">
            {monthly && availability.month
              ? formatChatDate(availability.month, language)
              : availability.date
                ? formatChatDate(availability.date, language)
                : de
                  ? "Nächster freier Tag"
                  : "Next available date"}
            {` · Europe/Berlin (${timeZones || "CET/CEST"})`}
          </p>
        </div>
      </div>

      {availability.accepting_new_patients === false && (
        <p className="text-xs text-warning">
          {de
            ? "Keine Aufnahme neuer Patienten. Die Termine dienen nur zur Ansicht."
            : "Not accepting new patients; schedule availability only."}
        </p>
      )}
      {!notFound && availability.accepting_new_patients === null && (
        <p className="text-xs text-muted-foreground">
          {de
            ? "Es ist nicht bekannt, ob neue Patienten aufgenommen werden."
            : "New-patient acceptance is unknown."}
        </p>
      )}

      {notFound ? (
        <p className="text-sm text-muted-foreground">
          {de
            ? "Dieses Arztprofil wurde im aktiven Verzeichnis nicht gefunden."
            : "This doctor could not be found in the active directory."}
        </p>
      ) : monthly ? (
        <>
          {!availableDays && (
            <p className="text-sm text-muted-foreground">
              {de
                ? "In diesem Monat sind keine Termine frei."
                : "No available dates in this month."}
            </p>
          )}
          <ul
            aria-label={de ? "Monatsübersicht" : "Monthly availability"}
            className="grid grid-cols-2 gap-2 sm:grid-cols-3"
          >
            {availability.days.map((day) => (
              <li
                key={day.date}
                className={`rounded-lg px-3 py-2 text-xs ${day.available ? "bg-success-subtle text-success" : "bg-muted text-muted-foreground"}`}
              >
                <time dateTime={day.date} className="block font-medium">
                  {formatChatDate(day.date, language)}
                </time>
                <span>
                  {day.available
                    ? de
                      ? "Verfügbar"
                      : "Available"
                    : de
                      ? "Nicht verfügbar"
                      : "Unavailable"}
                </span>
              </li>
            ))}
          </ul>
        </>
      ) : availability.slots.length ? (
        <>
          <ul
            aria-label={
              de
                ? "Freie Termine in Berliner Zeit (nur zur Ansicht)"
                : "Available start times in Berlin (read-only)"
            }
            className="grid grid-cols-2 gap-2 sm:grid-cols-3"
          >
            {availability.slots.map((slot) => (
              <li
                key={slot.startAt}
                className="flex min-h-11 items-center justify-center rounded-lg border border-border bg-background px-2.5 text-sm font-medium"
              >
                <time dateTime={slot.startAt}>
                  {slot.berlin_start.split(" ")[0]}
                </time>
              </li>
            ))}
          </ul>
          {availability.total_slots > availability.slots.length && (
            <p className="text-xs text-muted-foreground">
              {de
                ? `${availability.slots.length} von ${count} freien Terminen angezeigt.`
                : `Showing ${availability.slots.length} of ${count} available times.`}
            </p>
          )}
        </>
      ) : (
        <p className="text-sm text-muted-foreground">
          {availability.mode === "next" && !availability.date
            ? de
              ? `In den nächsten ${windowDays} Tagen wurden keine freien Termine gefunden.`
              : `No availability was found within the ${windowDays}-day search window.`
            : de
              ? "An diesem Tag sind keine Termine frei."
              : "No available time slots for this date."}
        </p>
      )}

      <p className="text-xs leading-relaxed text-muted-foreground">
        {availability.demonstration_data &&
          (de ? "Demoprofile. " : "Demo profiles. ")}
        {de
          ? "Momentaufnahme zur Ansicht. Zeiten können sich ändern. Noch kein Termin reserviert oder gebucht."
          : "Read-only availability snapshot; times may change. Nothing is reserved or booked."}
      </p>
    </article>
  );
}
