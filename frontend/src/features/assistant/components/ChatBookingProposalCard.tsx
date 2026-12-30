import { useEffect, useLayoutEffect, useRef, useState } from "react";
import axios from "axios";
import {
  useIsMutating,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import { Link } from "react-router";
import { CalendarDays, MapPin } from "lucide-react";
import { formatInTimeZone } from "date-fns-tz";
import {
  appointmentKeys,
  bookAppointment,
  getMyAppointments,
} from "@/api/appointments";
import { getDoctorAvailability, getDoctorBySlug } from "@/api/doctors";
import type { ChatBookingProposal } from "@/api/chat";
import { chatBookingMutationKey } from "@/api/chat";
import type { AuthUser } from "@/api/auth";
import { Button } from "@/components/ui/button";
import { appointmentTimeFormatter } from "@/features/appointments/utils/appointmentFormatters";
import { invalidateDoctorAvailability } from "@/features/doctors/queries/invalidateDoctorAvailability";
import {
  chatSpecialty,
  formatChatDate,
  type ChatLanguage,
} from "../utils/chatLocalization";
import type { ProposalOutcome } from "../utils/chatStorage";

const bookingErrors = {
  en: {
    rejected:
      "These booking details were rejected. Please request a fresh proposal.",
    expired: "Your session has expired. Please sign in again.",
    forbidden: "Booking requires an active, email-verified patient account.",
    doctor: "This doctor is no longer available. Please choose another doctor.",
    conflict: "This slot is no longer available. Please choose another time.",
    rateLimit: "Too many requests. Please wait before trying again.",
    network:
      "Unable to check booking details. Please check your connection and try again.",
    stale:
      "This proposal is no longer available. Please ask for a fresh available time.",
    checking:
      "The booking outcome is uncertain. Checking My Appointments; do not submit again.",
    missing:
      "No matching appointment is visible yet. Check My Appointments again before requesting a new proposal.",
    refresh:
      "Unable to refresh My Appointments. Check your connection and refresh below before booking again.",
  },
  de: {
    rejected:
      "Die Buchungsdaten wurden abgelehnt. Bitte fordern Sie einen neuen Vorschlag an.",
    expired: "Ihre Sitzung ist abgelaufen. Bitte melden Sie sich erneut an.",
    forbidden:
      "Für die Buchung benötigen Sie ein aktives Patientenkonto mit bestätigter E-Mail-Adresse.",
    doctor:
      "Dieses Arztprofil ist nicht mehr verfügbar. Bitte wählen Sie ein anderes aus.",
    conflict:
      "Dieser Termin ist nicht mehr frei. Bitte wählen Sie eine andere Uhrzeit.",
    rateLimit:
      "Zu viele Anfragen. Bitte warten Sie einen Moment und versuchen Sie es erneut.",
    network:
      "Die Buchungsdaten konnten nicht geprüft werden. Bitte prüfen Sie Ihre Verbindung und versuchen Sie es erneut.",
    stale:
      "Dieser Vorschlag ist nicht mehr verfügbar. Bitte fragen Sie nach einem neuen Termin.",
    checking:
      "Der Buchungsstatus ist unklar. Ihre Termine werden geprüft. Bitte buchen Sie nicht erneut.",
    missing:
      "Noch kein passender Termin sichtbar. Prüfen Sie Ihre Termine erneut, bevor Sie einen neuen Vorschlag anfordern.",
    refresh:
      "Ihre Termine konnten nicht aktualisiert werden. Prüfen Sie Ihre Verbindung und aktualisieren Sie unten die Liste, bevor Sie erneut buchen.",
  },
};

interface Props {
  proposal: ChatBookingProposal;
  isLatest: boolean;
  language: ChatLanguage;
  accountId: string;
  outcome?: ProposalOutcome;
  onOutcome: (outcome: ProposalOutcome) => void;
}

export function ChatBookingProposalCard({
  proposal,
  isLatest,
  language,
  accountId,
  outcome,
  onOutcome,
}: Props) {
  const de = language === "de";
  const client = useQueryClient();
  const locked = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const [error, setError] = useState<keyof typeof bookingErrors.en | "">("");
  const [loginRequired, setLoginRequired] = useState(false);
  const [checking, setChecking] = useState(false);
  const superseded = !isLatest && !outcome;
  // Stale callbacks and async checks must see the latest committed eligibility.
  const canConfirm = useRef(false);
  useLayoutEffect(() => {
    canConfirm.current = isLatest && !outcome && !loginRequired;
    return () => {
      canConfirm.current = false;
    };
  }, [isLatest, outcome, loginRequired]);
  const bookingBusy =
    useIsMutating({ mutationKey: chatBookingMutationKey }) > 0;
  const refresh = () =>
    Promise.allSettled([
      client.invalidateQueries({ queryKey: appointmentKeys.all }),
      invalidateDoctorAvailability(client, proposal.doctor_slug),
    ]);
  const isCurrentSession = () => {
    const user = client.getQueryData<AuthUser | null>(["auth", "me"]);
    return mounted.current && user?._id === accountId;
  };
  async function findExisting() {
    if (!isCurrentSession()) throw new Error("Session changed");
    await client.cancelQueries({
      queryKey: appointmentKeys.list(accountId),
      exact: true,
    });
    const appointments = await client.fetchQuery({
      queryKey: appointmentKeys.list(accountId),
      queryFn: async ({ signal }) => {
        if (!isCurrentSession()) throw new Error("Session changed");
        const result = await getMyAppointments(signal);
        if (!isCurrentSession()) throw new Error("Session changed");
        return result;
      },
      staleTime: 0,
      retry: false,
    });
    return appointments.some(
      (item) =>
        item.status !== "cancelled" &&
        item.doctorId?._id === proposal.doctor_id &&
        Date.parse(item.startsAt) === Date.parse(proposal.startAt),
    );
  }
  function showError(cause: unknown) {
    const status = axios.isAxiosError(cause)
      ? cause.response?.status
      : undefined;
    setLoginRequired(status === 401);
    setError(
      status === 400
        ? "rejected"
        : status === 401
          ? "expired"
          : status === 403
            ? "forbidden"
            : status === 404
              ? "doctor"
              : status === 409
                ? "conflict"
                : status === 429
                  ? "rateLimit"
                  : "network",
    );
  }
  const mutation = useMutation({
    mutationKey: chatBookingMutationKey,
    retry: false,
    mutationFn: async () => {
      if (!canConfirm.current) return;
      // Fresh reads for every explicit confirmation, including restored proposals.
      // Never trust persisted slot/doctor information as authorization to book.
      if (await findExisting()) {
        onOutcome("existing");
        return;
      }
      const doctor = await getDoctorBySlug(proposal.doctor_slug);
      const date = formatInTimeZone(
        proposal.startAt,
        "Europe/Berlin",
        "yyyy-MM-dd",
      );
      const availability = await getDoctorAvailability(
        proposal.doctor_slug,
        date,
      );
      const valid =
        doctor._id === proposal.doctor_id &&
        doctor.acceptingNewPatients === true &&
        Date.parse(proposal.startAt) > Date.now() &&
        availability.slots.some(
          (slot) =>
            Date.parse(slot.startAt) === Date.parse(proposal.startAt) &&
            Date.parse(slot.endAt) === Date.parse(proposal.endAt),
        );
      if (!valid) {
        setError("stale");
        await refresh();
        return;
      }
      try {
        if (!canConfirm.current || !isCurrentSession()) return;
        // Only this button-triggered mutation may submit. No text-driven booking.
        await bookAppointment({
          doctorId: proposal.doctor_id,
          startsAt: proposal.startAt,
        });
        onOutcome("confirmed"); // bookAppointment accepts HTTP 201 only.
        await refresh();
      } catch (cause) {
        const status = axios.isAxiosError(cause)
          ? cause.response?.status
          : undefined;
        if (status === undefined || status >= 500 || status < 400) {
          // A timeout/server failure may follow a committed transaction. Never POST again.
          onOutcome("uncertain");
          setError("checking");
          try {
            if (await findExisting()) {
              onOutcome("existing");
              setError("");
            } else setError("missing");
          } catch {
            setError("refresh");
          }
        } else {
          showError(cause);
        }
        await refresh();
      }
    },
    onError: showError,
  });

  if (outcome === "dismissed")
    return (
      <p className="mt-3 text-xs text-muted-foreground">
        {de
          ? "Terminvorschlag verworfen. Es wurde keine Stornierung angefordert."
          : "Booking proposal dismissed. No cancellation was requested."}
      </p>
    );
  const busy = bookingBusy || checking;
  const start = new Date(proposal.startAt);
  const end = new Date(proposal.endAt);
  const zone =
    proposal.berlin_start.match(/\bCE(?:S)?T$/)?.[0] ??
    formatInTimeZone(start, proposal.timeZone, "zzz");
  const endZone =
    proposal.berlin_end.match(/\bCE(?:S)?T$/)?.[0] ??
    formatInTimeZone(end, proposal.timeZone, "zzz");
  return (
    <section
      aria-label={de ? "Terminvorschlag" : "Booking proposal"}
      aria-busy={busy}
      className="mt-3 space-y-3 rounded-xl border border-border bg-card p-3 text-sm"
    >
      <div>
        <p className="font-semibold">Dr. {proposal.doctor_name}</p>
        <p className="text-muted-foreground">
          {chatSpecialty(proposal.specialty, language)}
        </p>
      </div>
      <div className="flex items-start gap-2">
        <CalendarDays className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <div>
          <p>{formatChatDate(proposal.startAt, language)}</p>
          <p>
            <time className="font-semibold" dateTime={proposal.startAt}>
              {appointmentTimeFormatter.format(start)}
            </time>
            {zone !== endZone && ` ${zone}`} –{" "}
            <time dateTime={proposal.endAt}>
              {appointmentTimeFormatter.format(end)}
            </time>
            {de && zone === endZone ? " Uhr" : ` ${endZone}`} (Europe/Berlin)
          </p>
        </div>
      </div>
      <p className="flex items-start gap-2">
        <MapPin className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>
          {[
            proposal.clinic?.name,
            proposal.clinic?.streetAddress,
            proposal.clinic?.postalCode,
            proposal.clinic?.city,
          ]
            .filter(Boolean)
            .join(", ") ||
            (de
              ? "Keine Praxisdetails verfügbar"
              : "Clinic details unavailable")}
        </span>
      </p>
      {outcome === "confirmed" ? (
        <p role="status" className="font-medium text-primary">
          {de
            ? "Termin erfolgreich gebucht."
            : "Appointment confirmed. Your booking was successful."}
        </p>
      ) : outcome === "existing" ? (
        <p role="status">
          {de
            ? "Dieser Termin ist bereits unter „Meine Termine“ aufgeführt. Bitte prüfen Sie ihn, bevor Sie erneut buchen."
            : "A matching appointment is already in My Appointments. Review it before booking again."}
        </p>
      ) : outcome === "uncertain" ? (
        <p role="status">
          {de
            ? "Der Buchungsstatus ist unklar. Aktualisieren Sie Ihre Termine, bevor Sie einen neuen Vorschlag anfordern."
            : "The booking outcome is uncertain. Refresh My Appointments before requesting another proposal."}
        </p>
      ) : superseded ? (
        <p role="status" className="text-xs text-muted-foreground">
          {de
            ? "Durch einen neueren Buchungsvorschlag ersetzt"
            : "Replaced by a newer booking proposal"}
        </p>
      ) : (
        <p className="text-xs text-muted-foreground">
          {de
            ? "Noch kein Termin reserviert. Bei der Bestätigung wird die Verfügbarkeit erneut geprüft."
            : "Nothing is reserved. Availability is checked again when you confirm."}
        </p>
      )}
      {error && (
        <p role="alert" className="text-destructive">
          {bookingErrors[language][error]}
        </p>
      )}
      <div className="flex flex-wrap gap-2 [&>*]:h-auto [&>*]:min-h-8 [&>*]:max-w-full [&>*]:whitespace-normal">
        {!outcome && (
          <>
            <Button
              type="button"
              disabled={superseded || busy || loginRequired}
              onClick={async () => {
                if (
                  !canConfirm.current ||
                  locked.current ||
                  client.isMutating({ mutationKey: chatBookingMutationKey })
                )
                  return;
                locked.current = true;
                setError("");
                try {
                  await mutation.mutateAsync();
                } catch {
                  /* onError displays safe feedback */
                } finally {
                  locked.current = false;
                }
              }}
            >
              {busy && !superseded
                ? de
                  ? "Prüfung / Buchung…"
                  : "Checking / booking…"
                : de
                  ? "Buchung bestätigen"
                  : "Confirm Booking"}
            </Button>
            {!superseded && (
              <Button
                type="button"
                variant="outline"
                disabled={busy}
                onClick={() => onOutcome("dismissed")}
              >
                {de ? "Abbrechen" : "Cancel"}
              </Button>
            )}
          </>
        )}
        {outcome === "uncertain" && (
          <Button
            type="button"
            variant="outline"
            disabled={busy}
            onClick={async () => {
              if (locked.current) return;
              locked.current = true;
              setChecking(true);
              try {
                if (await findExisting()) {
                  onOutcome("existing");
                  setError("");
                } else setError("missing");
              } catch (cause) {
                showError(cause);
              } finally {
                locked.current = false;
                setChecking(false);
              }
            }}
          >
            {de ? "Meine Termine aktualisieren" : "Refresh My Appointments"}
          </Button>
        )}
        {outcome && (
          <Button
            nativeButton={false}
            variant="outline"
            render={<Link to="/appointments" />}
          >
            {de ? "Meine Termine ansehen" : "View My Appointments"}
          </Button>
        )}
        {loginRequired && (
          <Button
            nativeButton={false}
            render={<Link to="/login" state={{ from: "/assistant" }} />}
          >
            {de ? "Zur Anmeldung" : "Go to Login"}
          </Button>
        )}
      </div>
    </section>
  );
}
