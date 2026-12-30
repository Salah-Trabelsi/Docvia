import express from "express";
import cors from "cors";
import { validateEnv } from "./config/env.js";
import { errorHandler } from "./middleware/errorHandler.js";
import healthRoutes from "./routes/healthRoutes.js";
import doctorRoutes from "./routes/doctorRoutes.js";
import authRoutes from "./routes/authRoutes.js";
import userRoutes from "./routes/userRoutes.js";
import appointmentRoutes from "./routes/appointmentRoutes.js";
import chatRoutes from "./routes/chatRoutes.js";

import notificationRoutes from "./routes/notificationRoutes.js";
import { serveFrontend } from "./middleware/frontendAssets.js";

export const env = validateEnv();

const app = express();
app.disable("x-powered-by");
app.use((_req, res, next) => {
  res.set({
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy":
      "frame-ancestors 'none'; base-uri 'self'; object-src 'none'",
  });
  next();
});
// Default: ignore forwarded client addresses. Configure only verified ingress
// proxy networks; never assume a hop count or trust arbitrary X-Forwarded-For.
app.set(
  "trust proxy",
  env.TRUSTED_PROXY_CIDRS.length ? env.TRUSTED_PROXY_CIDRS : false,
);
app.use(cors({ origin: env.FRONTEND_URL, credentials: true }));
app.use("/api/chat", chatRoutes);
app.use(express.json());
app.use("/api", healthRoutes);
app.use("/api/doctors", doctorRoutes);
app.use("/api/auth", authRoutes);
app.use("/api/users", userRoutes);
app.use("/api/appointments", appointmentRoutes);
app.use("/api/notifications", notificationRoutes);
if (env.SERVE_FRONTEND) serveFrontend(app);
app.use(errorHandler);

export default app;
