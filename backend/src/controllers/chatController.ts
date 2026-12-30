import type { Request, Response } from "express";
import { z } from "zod";
import { User } from "../models/User.js";
import { ChatServiceError, forwardChat } from "../services/chatService.js";

// Match Python's character limits (Unicode code points, rather than UTF-16 units).
const message = z
  .string()
  .trim()
  .refine((value) => {
    const length = [...value].length;
    return length >= 1 && length <= 2000;
  });
const chatSchema = z
  .object({
    message,
    history: z
      .array(
        z
          .object({ role: z.enum(["user", "assistant"]), content: message })
          .strict(),
      )
      .max(12)
      .default([]),
  })
  .strict()
  .refine(
    (value) =>
      [...value.message].length +
        value.history.reduce(
          (total, item) => total + [...item.content].length,
          0,
        ) <=
      12_000,
  );

export async function chat(req: Request, res: Response) {
  const parsed = chatSchema.safeParse(req.body);
  if (!parsed.success) {
    res.status(400).json({
      message:
        "Provide a message of 1–2000 characters and up to 12 user/assistant history messages, with at most 12000 characters in total.",
    });
    return;
  }

  const abort = new AbortController();
  const onClose = () => {
    if (!res.writableEnded) abort.abort();
  };
  res.on("close", onClose);
  try {
    const patient = await User.findById(res.locals.userId)
      .select("role isActive isEmailVerified +sessionVersion")
      .lean();
    if (
      !patient ||
      !patient.isActive ||
      (patient.sessionVersion ?? 0) !== res.locals.sessionVersion
    ) {
      res
        .status(401)
        .json({ message: "Session is no longer valid. Please sign in again." });
      return;
    }
    if (patient.role !== "patient") {
      res
        .status(403)
        .json({ message: "Only patients can access the assistant." });
      return;
    }
    if (!patient.isEmailVerified) {
      res
        .status(403)
        .json({ message: "Verify your email before using the assistant." });
      return;
    }

    const result = await forwardChat(parsed.data, abort.signal);
    if (!res.destroyed) res.json(result);
  } catch (error) {
    if (res.destroyed) return;
    if (error instanceof ChatServiceError) {
      res.status(error.status).json({ message: error.message });
      return;
    }
    res.status(500).json({
      message: "Unable to process your request. Please try again later.",
    });
  } finally {
    res.off("close", onClose);
  }
}
