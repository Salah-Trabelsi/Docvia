import axios from "axios";
import { api } from "@/lib/axios";

export const chatBookingMutationKey = ["chat-booking"] as const;

export interface ChatHistoryMessage {
  role: "user" | "assistant";
  content: string;
}

export interface ChatDoctor {
  id: string;
  slug: string | null;
  full_name: string;
  specialty: string;
  city: string | null;
  price_per_hour: number | null;
  currency: string | null;
  portrait_url: string | null;
}

export interface ChatSearch {
  doctors: ChatDoctor[];
  total_matches: number;
  returned_count: number;
  demonstration_data: boolean;
  notice: string;
}

export interface ChatAvailabilitySlot {
  startAt: string;
  endAt: string;
  berlin_date: string;
  berlin_start: string;
  berlin_end: string;
}

export interface ChatAvailability {
  doctor_slug: string;
  mode: "date" | "month" | "next";
  status: "available" | "no_availability" | "doctor_not_found";
  timeZone: "Europe/Berlin";
  date: string | null;
  month: string | null;
  accepting_new_patients: boolean | null;
  slots: ChatAvailabilitySlot[];
  total_slots: number;
  days: { date: string; available: boolean }[];
  search_window_days: number | null;
  demonstration_data: boolean;
  notice: string;
}

export interface ChatResponse {
  message: string;
  searches: ChatSearch[];
  availability?: ChatAvailability[];
  booking_proposals?: ChatBookingProposal[];
  demonstration_data: boolean;
}

export interface ChatBookingProposal extends ChatAvailabilitySlot {
  status: "pending_confirmation";
  doctor_id: string;
  doctor_slug: string;
  doctor_name: string;
  specialty: string;
  clinic: {
    name: string | null;
    streetAddress: string | null;
    city: string | null;
    postalCode: string | null;
    country: string | null;
  } | null;
  timeZone: "Europe/Berlin";
  notice: string;
}

export async function sendChat(
  message: string,
  history: ChatHistoryMessage[],
  signal: AbortSignal,
) {
  const { data } = await api.post<ChatResponse>(
    "/chat",
    { message, history },
    {
      withCredentials: true,
      timeout: 75_000,
      signal,
    },
  );
  return data;
}

export function chatErrorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    if (status === 401)
      return "Your session has expired. Please sign in again.";
    if (status === 403)
      return "Chat requires an active, email-verified patient account. Please check your account and try again.";
    if (status === 429) {
      const seconds = Number(error.response?.headers["retry-after"]);
      return Number.isFinite(seconds) && seconds > 0
        ? `Too many messages. Please wait ${Math.ceil(seconds)} seconds before trying again.`
        : "Too many messages. Please wait a moment before trying again.";
    }
    if (
      status === 504 ||
      error.code === "ECONNABORTED" ||
      error.code === "ETIMEDOUT"
    ) {
      return "The assistant took too long to respond. You can try sending your message again.";
    }
    if (status === 400 || status === 413 || status === 422) {
      return "Your message could not be accepted. Try a shorter message or clear the conversation.";
    }
    if (!error.response)
      return "Unable to reach the assistant. Check your connection and try again.";
  }
  return "The assistant is temporarily unavailable. Please try again shortly.";
}
