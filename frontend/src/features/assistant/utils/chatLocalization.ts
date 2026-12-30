import type { ChatHistoryMessage } from "@/api/chat";
import type { Specialty } from "@/features/doctors/types/doctor.types";
import { bookingTimeZone } from "@/features/doctors/utils/availability";

export type ChatLanguage = "en" | "de";

// Use conversational words only. Names, places, specialties and short acknowledgments
// provide no signal, so an ambiguous turn inherits the last clear patient language.
const german = new Set(
  "ich mir mich wir sie du einen eine der die das für möchte suche brauche habe hat ist gibt kann kannst können welche wann wie zeig zeige buchen termin termine verfügbar frei passt wäre morgen heute hallo".split(
    " ",
  ),
);
const english = new Set(
  "i my me we you she he the for would want find need looking have has is are can could does which when what how show book appointment appointments available availability works tomorrow today hello".split(
    " ",
  ),
);

export function chatLanguage(
  messages: readonly ChatHistoryMessage[],
): ChatLanguage {
  for (let i = messages.length - 1; i >= 0; i--) {
    if (messages[i].role !== "user") continue;
    const words = messages[i].content.toLowerCase().match(/\p{L}+/gu) ?? [];
    let score = 0;
    for (const word of words) {
      if (german.has(word)) score++;
      if (english.has(word)) score--;
    }
    if (score !== 0) return score > 0 ? "de" : "en";
  }
  return "en";
}

const specialties: Readonly<Record<string, string>> = {
  Cardiology: "Kardiologie",
  Dermatology: "Dermatologie",
  Neurology: "Neurologie",
  Pediatrics: "Kinder- und Jugendmedizin",
  Orthopedics: "Orthopädie",
  Gynecology: "Gynäkologie",
  ENT: "Hals-Nasen-Ohren-Heilkunde",
  "General Medicine": "Allgemeinmedizin",
  Ophthalmology: "Augenheilkunde",
  Psychiatry: "Psychiatrie",
} satisfies Record<Specialty, string>;

export function chatSpecialty(specialty: string, language: ChatLanguage) {
  return language === "de" && Object.hasOwn(specialties, specialty)
    ? specialties[specialty]
    : specialty;
}

const demoNotice =
  "Docvia doctor profiles and seeded ratings, review totals and patient statistics are demonstration data, not real patient feedback or outcomes.";

export function chatSearchNotice(notice: string, language: ChatLanguage) {
  if (language === "en") return notice;
  return notice.replace(
    demoNotice,
    "Die Arztprofile, Bewertungen, Bewertungszahlen und Patientenstatistiken sind Demodaten. Sie geben keine echten Patientenmeinungen oder Behandlungsergebnisse wieder.",
  );
}

const dateFormats = {
  de: new Intl.DateTimeFormat("de-DE", {
    timeZone: bookingTimeZone,
    weekday: "long",
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  }),
  en: new Intl.DateTimeFormat("en-GB", {
    timeZone: bookingTimeZone,
    weekday: "long",
    day: "numeric",
    month: "short",
    year: "numeric",
  }),
};

export function formatChatDate(value: string, language: ChatLanguage) {
  // Noon UTC stays on the same Berlin calendar day in both CET and CEST.
  const monthOnly = value.length === 7;
  const date = new Date(
    value.includes("T")
      ? value
      : `${monthOnly ? `${value}-01` : value}T12:00:00Z`,
  );
  if (!Number.isFinite(date.getTime())) return value;
  if (monthOnly)
    return date.toLocaleDateString(language === "de" ? "de-DE" : "en-GB", {
      timeZone: bookingTimeZone,
      month: "long",
      year: "numeric",
    });
  return dateFormats[language].format(date);
}
