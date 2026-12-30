import { z } from "zod";

const MAX_MESSAGES = 40;
const MAX_STORAGE_CHARACTERS = 100_000;
const storageKey = (userId: string) => `docvia:assistant:v1:${userId}`;

const calendarDate = z
  .string()
  .regex(/^\d{4}-\d{2}-\d{2}$/)
  .refine((value) => {
    const date = new Date(`${value}T12:00:00Z`);
    return (
      Number.isFinite(date.getTime()) &&
      date.toISOString().slice(0, 10) === value
    );
  });
const utcTimestamp = z
  .string()
  .max(40)
  .regex(/T.*(?:Z|\+00:00)$/)
  .refine((value) => Number.isFinite(Date.parse(value)));
export const bookingProposalSchema = z
  .object({
    status: z.literal("pending_confirmation"),
    doctor_id: z.string().regex(/^[a-f\d]{24}$/i),
    doctor_slug: z
      .string()
      .max(160)
      .regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/),
    doctor_name: z.string().min(1).max(300),
    specialty: z.string().max(200),
    clinic: z
      .object({
        name: z.string().max(300).nullable(),
        streetAddress: z.string().max(500).nullable(),
        city: z.string().max(200).nullable(),
        postalCode: z.string().max(50).nullable(),
        country: z.string().max(200).nullable(),
      })
      .nullable(),
    startAt: utcTimestamp,
    endAt: utcTimestamp,
    berlin_date: calendarDate,
    berlin_start: z.string().max(30),
    berlin_end: z.string().max(30),
    timeZone: z.literal("Europe/Berlin"),
    notice: z.string().max(2000),
  })
  .refine((value) => Date.parse(value.endAt) > Date.parse(value.startAt));
export type ProposalOutcome =
  "dismissed" | "confirmed" | "uncertain" | "existing";
const availabilitySchema = z.object({
  doctor_slug: z
    .string()
    .max(160)
    .regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/),
  mode: z.enum(["date", "month", "next"]),
  status: z.enum(["available", "no_availability", "doctor_not_found"]),
  timeZone: z.literal("Europe/Berlin"),
  date: calendarDate.nullable(),
  month: z
    .string()
    .regex(/^\d{4}-(0[1-9]|1[0-2])$/)
    .nullable(),
  accepting_new_patients: z.boolean().nullable(),
  slots: z
    .array(
      z
        .object({
          startAt: utcTimestamp,
          endAt: utcTimestamp,
          berlin_date: calendarDate,
          berlin_start: z.string().regex(/^([01]\d|2[0-3]):[0-5]\d CE(?:S)?T$/),
          berlin_end: z.string().regex(/^([01]\d|2[0-3]):[0-5]\d CE(?:S)?T$/),
        })
        .refine((slot) => Date.parse(slot.endAt) > Date.parse(slot.startAt)),
    )
    .max(24),
  total_slots: z.number().int().nonnegative(),
  days: z
    .array(z.object({ date: calendarDate, available: z.boolean() }))
    .max(31),
  search_window_days: z.number().int().positive().max(30).nullable(),
  demonstration_data: z.boolean(),
  notice: z.string().max(2000),
});

// Whitelist only rendered conversation data; discard unknown properties.
const doctorSchema = z.object({
  id: z.string().min(1).max(100),
  slug: z.string().min(1).max(200).nullable(),
  full_name: z.string().min(1).max(300),
  specialty: z.string().max(200),
  city: z.string().max(200).nullable(),
  price_per_hour: z.number().finite().nonnegative().nullable(),
  currency: z.string().max(20).nullable(),
  portrait_url: z.string().max(2048).nullable(),
});
const messageSchema = z.object({
  id: z
    .number()
    .int()
    .nonnegative()
    .max(Number.MAX_SAFE_INTEGER - 1),
  role: z.enum(["user", "assistant"]),
  content: z.string().trim().min(1).max(8000),
  searches: z
    .array(
      z.object({
        doctors: z.array(doctorSchema).max(50),
        total_matches: z.number().int().nonnegative(),
        returned_count: z.number().int().nonnegative(),
        demonstration_data: z.boolean(),
        notice: z.string().max(2000),
      }),
    )
    .max(3)
    .optional(),
  availability: z.array(availabilitySchema).max(3).optional(),
  booking_proposals: z.array(bookingProposalSchema).max(3).optional(),
  booking_outcomes: z
    .record(
      z.string(),
      z.enum(["dismissed", "confirmed", "uncertain", "existing"]),
    )
    .optional(),
});
export type StoredChatMessage = z.infer<typeof messageSchema>;

const conversationSchema = z
  .object({
    version: z.literal(1),
    userId: z.string().min(1),
    messages: z.array(messageSchema).max(MAX_MESSAGES),
  })
  .refine(
    ({ messages }) =>
      new Set(messages.map((message) => message.id)).size === messages.length &&
      messages.length % 2 === 0 &&
      messages.every(
        (message, index) =>
          message.role === (index % 2 === 0 ? "user" : "assistant"),
      ),
  );

export function clearSavedChat(userId: string) {
  try {
    localStorage.removeItem(storageKey(userId));
  } catch {
    // Storage can be disabled by the browser; in-memory chat still works.
  }
}

export function restoreChat(userId: string): StoredChatMessage[] {
  try {
    const raw = localStorage.getItem(storageKey(userId));
    if (!raw) return [];
    if (raw.length > MAX_STORAGE_CHARACTERS) throw new Error("Oversized chat");
    const saved = conversationSchema.safeParse(JSON.parse(raw));
    if (!saved.success || saved.data.userId !== userId) {
      clearSavedChat(userId);
      return [];
    }
    return saved.data.messages;
  } catch {
    clearSavedChat(userId);
    return [];
  }
}

export function saveChat(userId: string, messages: StoredChatMessage[]) {
  const saved = conversationSchema.safeParse({
    version: 1,
    userId,
    messages: messages.slice(-MAX_MESSAGES),
  });
  if (!saved.success) return;
  // Trim whole exchanges, keeping the newest completed context.
  let serialized = JSON.stringify(saved.data);
  while (
    serialized.length > MAX_STORAGE_CHARACTERS &&
    saved.data.messages.length
  ) {
    saved.data.messages.splice(0, 2);
    serialized = JSON.stringify(saved.data);
  }
  try {
    localStorage.setItem(storageKey(userId), serialized);
  } catch {
    // Quota/security failures must not interrupt a successful conversation.
  }
}
