import { Router, json } from "express";
import type { ErrorRequestHandler } from "express";
import { requireAuth } from "../middleware/requireAuth.js";
import { chatRateLimit } from "../middleware/abuseProtection.js";
import { chat } from "../controllers/chatController.js";

const router = Router();

// Mounted before the global JSON parser so this limit applies while reading
// the payload, including chunked requests. requireAuth also enforces CSRF.
router.post("/", requireAuth, chatRateLimit, json({ limit: "64kb" }), chat);

const bodyErrorHandler: ErrorRequestHandler = (
  error: unknown,
  _req,
  res,
  next,
) => {
  if (typeof error === "object" && error !== null && "type" in error) {
    if (error.type === "entity.too.large") {
      res.status(413).json({ message: "Chat request is too large." });
      return;
    }
    if (error.type === "entity.parse.failed") {
      res.status(400).json({ message: "Invalid JSON request body." });
      return;
    }
  }
  next(error);
};
router.use(bodyErrorHandler);

export default router;
