import { useState } from "react";
import { Link } from "react-router";
import { UserRound } from "lucide-react";
import type { ChatDoctor } from "@/api/chat";
import { Button } from "@/components/ui/button";
import { chatSpecialty, type ChatLanguage } from "../utils/chatLocalization";

export function ChatDoctorCard({
  doctor,
  language,
}: {
  doctor: ChatDoctor;
  language: ChatLanguage;
}) {
  const de = language === "de";
  const [imageFailed, setImageFailed] = useState(false);
  const imageUrl = doctor.portrait_url;
  const safeImage = imageUrl && /^(https?:\/\/|\/(?!\/))/.test(imageUrl);

  return (
    <article className="flex min-w-0 items-start gap-3 rounded-xl border border-border/60 bg-card p-3">
      <span className="flex size-14 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-muted text-muted-foreground">
        {safeImage && !imageFailed ? (
          <img
            src={imageUrl ?? undefined}
            alt=""
            loading="lazy"
            className="size-full object-cover"
            onError={() => setImageFailed(true)}
          />
        ) : (
          <UserRound aria-hidden="true" className="size-6" />
        )}
      </span>
      <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
        <p className="font-medium">Dr. {doctor.full_name}</p>
        <p className="text-sm text-muted-foreground">
          {chatSpecialty(doctor.specialty, language)}
        </p>
        <p className="text-xs text-muted-foreground">
          {doctor.city ?? (de ? "Ort nicht angegeben" : "City not provided")}
        </p>
        <p className="mt-1 text-sm">
          {doctor.price_per_hour === null
            ? de
              ? "Stundensatz nicht angegeben"
              : "Hourly price not provided"
            : `${doctor.price_per_hour.toLocaleString(de ? "de-DE" : "en-GB")} ${doctor.currency ?? (de ? "(Währung nicht angegeben)" : "(currency not provided)")} / ${de ? "Stunde" : "hour"}`}
        </p>
        {doctor.slug && (
          <Button
            render={<Link to={`/doctors/${encodeURIComponent(doctor.slug)}`} />}
            nativeButton={false}
            variant="link"
            className="mt-1 h-auto whitespace-normal p-0 text-brand-foreground"
          >
            {de ? "Profil ansehen" : "View doctor"}
          </Button>
        )}
      </div>
    </article>
  );
}
