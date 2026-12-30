import { z } from "zod";
import { validateEnv } from "../config/env.js";

const responseSchema = z
  .object({
    message: z.string().min(1),
    searches: z.array(z.record(z.unknown())),
    demonstration_data: z.boolean(),
  })
  .passthrough();

export type ChatInput = {
  message: string;
  history: { role: "user" | "assistant"; content: string }[];
};

export class ChatServiceError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function forwardChat(input: ChatInput, signal: AbortSignal) {
  const { DOCVIA_AI_API_URL, DOCVIA_AI_CHAT_SERVICE_TOKEN } = validateEnv();
  if (!DOCVIA_AI_CHAT_SERVICE_TOKEN) {
    throw new ChatServiceError(
      503,
      "The assistant is temporarily unavailable.",
    );
  }

  const timeout = AbortSignal.timeout(65_000);
  try {
    // The caller cannot choose a URL or headers. Never forward patient cookies.
    // No retries: an uncertain response must not start another paid model call.
    const response = await fetch(
      `${DOCVIA_AI_API_URL.replace(/\/+$/, "")}/chat`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          "X-Docvia-Service-Token": DOCVIA_AI_CHAT_SERVICE_TOKEN,
        },
        body: JSON.stringify(input),
        redirect: "error",
        signal: AbortSignal.any([timeout, signal]),
      },
    );
    if (!response.ok) {
      await response.body?.cancel();
      throw new ChatServiceError(
        503,
        "The assistant is temporarily unavailable.",
      );
    }
    const data: unknown = await response.json();
    if (!responseSchema.safeParse(data).success) {
      throw new ChatServiceError(
        502,
        "The assistant returned an invalid response.",
      );
    }
    // Preserve Python's response, including structured search data, unchanged.
    return data;
  } catch (error) {
    if (timeout.aborted) {
      throw new ChatServiceError(
        504,
        "The assistant took too long to respond. Please try again.",
      );
    }
    if (error instanceof ChatServiceError) throw error;
    throw new ChatServiceError(
      503,
      "The assistant is temporarily unavailable.",
    );
  }
}
