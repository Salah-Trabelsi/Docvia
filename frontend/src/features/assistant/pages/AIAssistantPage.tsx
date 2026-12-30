import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useIsMutating } from "@tanstack/react-query";
import {
  Broom,
  CalendarDays,
  FileText,
  Info,
  LoaderCircle,
  Search,
  Send,
  Sparkles,
  UserRound,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { chatBookingMutationKey, chatErrorMessage, sendChat } from "@/api/chat";
import type { ChatHistoryMessage } from "@/api/chat";
import { useAuth } from "@/features/auth/useAuth";
import { ChatDoctorCard } from "../components/ChatDoctorCard";
import { ChatAvailabilityCard } from "../components/ChatAvailabilityCard";
import { ChatBookingProposalCard } from "../components/ChatBookingProposalCard";
import { TypingText } from "../components/TypingText";
import { chatLanguage, chatSearchNotice } from "../utils/chatLocalization";
import {
  bookingProposalSchema,
  clearSavedChat,
  restoreChat,
  saveChat,
} from "../utils/chatStorage";
import type { StoredChatMessage } from "../utils/chatStorage";
import "./assistant-scroll.css";

const suggestions = [
  { icon: Search, text: "Find a cardiologist in Baden-Baden" },
  { icon: CalendarDays, text: "Show available appointment slots" },
  { icon: Info, text: "What are the services offered?" },
  { icon: UserRound, text: "Tell me about a specific doctor" },
  { icon: CalendarDays, text: "Help me book an appointment" },
  { icon: FileText, text: "General health information" },
];

type Message = StoredChatMessage & {
  failed?: boolean;
};

function visibleAvailability(messages: Message[]) {
  // Compare only with the last displayed snapshot so a change back is visible too.
  const latest = new Map<string, string>();
  return messages.map(({ availability, booking_proposals }) =>
    availability?.filter((item) => {
      const { doctor_slug: slug, date, slots } = item;
      if (item.mode === "month" || item.status === "doctor_not_found")
        return true;
      if (!slug || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug) || !date)
        return true;
      const day = new Date(date).toJSON();
      if (!day || day.slice(0, 10) !== date) return true;

      const key = slug + ":" + date;
      const intervals = slots.map(({ startAt, endAt }) => [
        Date.parse(startAt),
        Date.parse(endAt),
      ]);
      // Partial or invalid slot lists cannot establish equality.
      if (
        item.total_slots !== slots.length ||
        intervals.some(([start, end]) => !(start < end))
      ) {
        latest.delete(key);
        return true;
      }

      intervals.sort(
        ([startA, endA], [startB, endB]) => startA - startB || endA - endB,
      );
      const snapshot = JSON.stringify([
        item.status,
        item.accepting_new_patients,
        intervals,
      ]);
      const previous = latest.get(key);
      if (previous === snapshot) return false;
      // A changed schedule is useful even alongside a proposal.
      if (
        previous === undefined &&
        booking_proposals?.some(
          (proposal) =>
            proposal.doctor_slug === slug && proposal.berlin_date === date,
        )
      )
        return false;

      latest.set(key, snapshot);
      return true;
    }),
  );
}

export function AIAssistantPage() {
  const { user } = useAuth();
  // Remount before rendering a different account's state, not in a later effect.
  return user ? (
    <AssistantConversation key={user._id} accountId={user._id} />
  ) : null;
}

function AssistantConversation({ accountId }: { accountId: string }) {
  const [draft, setDraft] = useState("");
  const [messages, setMessages] = useState<Message[]>(() =>
    restoreChat(accountId),
  );
  const availabilityCards = useMemo(
    () => visibleAvailability(messages),
    [messages],
  );
  // Live and restored proposals are schema-validated. A resolved proposal still replaces older ones.
  const latestProposalMessage = messages.findLast(
    (message) =>
      message.role === "assistant" && message.booking_proposals?.length,
  );
  const language = chatLanguage(messages);
  const de = language === "de";
  const [isPending, setIsPending] = useState(false);
  const bookingPending =
    useIsMutating({ mutationKey: chatBookingMutationKey }) > 0;
  const [typingId, setTypingId] = useState<number | null>(null);
  const typingIdRef = useRef<number | null>(null);
  const followLatest = useRef(true);
  const lastScrollTop = useRef(0);
  const touchY = useRef<number | null>(null);
  const isBusy = isPending || typingId !== null || bookingPending;
  const [error, setError] = useState("");
  const activeRequest = useRef<AbortController | null>(null);
  const nextId = useRef(
    messages.reduce((highest, message) => Math.max(highest, message.id + 1), 0),
  );
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const messagesRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // saveChat accepts only complete exchanges, excluding pending/failed messages.
    if (messages.length === 0) clearSavedChat(accountId);
    else
      saveChat(
        accountId,
        messages.filter((message) => !message.failed),
      );
  }, [accountId, messages]);

  useEffect(
    () => () => {
      activeRequest.current?.abort();
      activeRequest.current = null;
    },
    [],
  );

  const scrollToLatest = useCallback(() => {
    const container = messagesRef.current;
    if (container && followLatest.current) {
      // Follow incremental growth without repeatedly restarting a smooth scroll.
      container.scrollTop = container.scrollHeight;
      lastScrollTop.current = container.scrollTop;
    }
  }, []);

  const finishTyping = useCallback(() => {
    typingIdRef.current = null;
    setTypingId(null);
  }, []);

  useLayoutEffect(() => {
    scrollToLatest();
  }, [messages, isPending, error, typingId, scrollToLatest]);

  async function sendMessage(value: string) {
    const content = value.trim();
    if (
      !content ||
      activeRequest.current ||
      typingIdRef.current !== null ||
      bookingPending
    )
      return;
    followLatest.current = true;
    // Keep recent context within the same limits as Express and Python.
    const history: ChatHistoryMessage[] = [];
    let remaining = 12_000 - [...content].length;
    for (const item of messages
      .filter((message) => !message.failed)
      .slice(-12)
      .reverse()) {
      const text = [...item.content].slice(0, 2000).join("").trim();
      if ([...text].length > remaining) break;
      history.unshift({ role: item.role, content: text });
      remaining -= [...text].length;
    }
    const controller = new AbortController();
    activeRequest.current = controller;
    setIsPending(true);
    setError("");
    const userId = nextId.current++;
    setMessages((previous) => [
      ...previous,
      { id: userId, role: "user", content },
    ]);
    setDraft("");
    inputRef.current?.focus({ preventScroll: true });
    try {
      const result = await sendChat(content, history, controller.signal);
      if (activeRequest.current !== controller) return;
      const assistantId = nextId.current++;
      const assistantMessage: Message = {
        id: assistantId,
        role: "assistant",
        content: result.message,
        searches: result.searches,
        availability: result.availability,
        booking_proposals: (result.booking_proposals ?? [])
          .slice(0, 3)
          .flatMap((proposal) => {
            const parsed = bookingProposalSchema.safeParse(proposal);
            return parsed.success ? [parsed.data] : [];
          }),
      };
      if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
        typingIdRef.current = assistantId;
        setTypingId(assistantId);
      }
      setMessages((previous) => [...previous, assistantMessage]);
    } catch (cause) {
      if (activeRequest.current !== controller || controller.signal.aborted)
        return;
      setError(chatErrorMessage(cause));
      setMessages((previous) =>
        previous.map((message) =>
          message.id === userId ? { ...message, failed: true } : message,
        ),
      );
      setDraft(content);
    } finally {
      if (activeRequest.current === controller) {
        activeRequest.current = null;
        setIsPending(false);
      }
    }
  }

  return (
    <section
      aria-label="AI Assistant"
      className="docvia-assistant flex min-h-0 min-w-0 flex-1 flex-col gap-3 overflow-hidden sm:gap-4"
    >
      {messages.length === 0 ? (
        <div className="assistant-scroll min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-contain px-1 sm:px-6">
          <div className="mx-auto flex min-h-full max-w-5xl flex-col items-center justify-center py-2 text-center">
            <span className="mb-3 flex size-16 shrink-0 items-center justify-center rounded-full bg-accent sm:size-20">
              <Sparkles
                aria-hidden="true"
                className="size-8 text-primary sm:size-10"
                strokeWidth={1.5}
              />
            </span>
            <h2>Hello! I&apos;m your Docvia AI Assistant</h2>
            <p className="mt-2 text-sm text-muted-foreground sm:text-base">
              You can ask me questions like:
            </p>
            <div className="mt-5 grid w-full grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {suggestions.map(({ icon: Icon, text }) => (
                <Button
                  key={text}
                  type="button"
                  variant="outline"
                  onClick={() => void sendMessage(text)}
                  disabled={isBusy}
                  className="h-auto min-h-14 justify-start gap-3 rounded-xl border-border/60 bg-card px-4 py-3 text-left text-sm font-normal whitespace-normal text-muted-foreground hover:bg-accent"
                >
                  <Icon
                    aria-hidden="true"
                    className="size-5"
                    strokeWidth={1.6}
                  />
                  <span>{text}</span>
                </Button>
              ))}
            </div>
          </div>
        </div>
      ) : (
        <div
          ref={messagesRef}
          role="log"
          aria-label="Conversation with Docvia AI Assistant"
          aria-live="polite"
          aria-relevant="additions"
          tabIndex={0}
          onScroll={(event) => {
            const container = event.currentTarget;
            if (container.scrollTop < lastScrollTop.current - 1)
              followLatest.current = false;
            else if (
              container.scrollHeight -
                container.clientHeight -
                container.scrollTop <
              24
            )
              followLatest.current = true;
            lastScrollTop.current = container.scrollTop;
          }}
          onWheel={(event) => {
            if (event.deltaY < 0) followLatest.current = false;
          }}
          onTouchStart={(event) => {
            touchY.current = event.touches[0]?.clientY ?? null;
          }}
          onTouchMove={(event) => {
            const y = event.touches[0]?.clientY;
            if (
              y !== undefined &&
              touchY.current !== null &&
              y > touchY.current
            )
              followLatest.current = false;
            touchY.current = y ?? null;
          }}
          className="assistant-scroll min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-contain rounded-xl px-2 py-3 [overflow-anchor:none] sm:px-6 lg:px-10"
        >
          <div className="mx-auto flex max-w-5xl flex-col gap-4">
            {messages.map((message, messageIndex) => (
              <div
                key={message.id}
                className={`max-w-[90%] rounded-2xl px-4 py-3 text-sm leading-relaxed shadow-panel sm:max-w-[80%] sm:px-5 sm:text-base ${
                  message.role === "user"
                    ? "self-end rounded-br-sm bg-accent"
                    : "self-start rounded-bl-sm bg-card"
                }`}
              >
                <span className="sr-only">
                  {message.role === "user" ? "You: " : "Docvia AI Assistant: "}
                </span>
                {message.id === typingId ? (
                  <TypingText
                    text={message.content}
                    onProgress={scrollToLatest}
                    onComplete={finishTyping}
                  />
                ) : (
                  <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">
                    {message.content}
                  </p>
                )}
                {message.failed && (
                  <p className="mt-1 text-xs text-muted-foreground">
                    No response received. Your message is ready to resend below.
                  </p>
                )}
                {message.id !== typingId &&
                  message.searches
                    ?.filter(
                      (search) =>
                        search.doctors.length > 0 ||
                        !message.searches?.some(
                          (item) => item.doctors.length > 0,
                        ),
                    )
                    .map((search, index) => (
                      <div key={index} className="mt-3 space-y-2">
                        {search.doctors.length > 0 ? (
                          <div className="grid gap-2 xl:grid-cols-2">
                            {search.doctors.map((doctor) => (
                              <ChatDoctorCard
                                key={doctor.id}
                                doctor={doctor}
                                language={language}
                              />
                            ))}
                          </div>
                        ) : (
                          <p className="text-sm text-muted-foreground">
                            {de
                              ? "Keine passenden Ärztinnen oder Ärzte gefunden."
                              : "No doctors matched this search."}
                          </p>
                        )}
                        <p className="text-xs text-muted-foreground">
                          {chatSearchNotice(search.notice, language)}{" "}
                          {de
                            ? "Stundensätze sind keine verbindlichen Terminpreise."
                            : "Hourly rates are not confirmed appointment fees."}
                        </p>
                      </div>
                    ))}
                {message.id !== typingId &&
                  availabilityCards[messageIndex]?.map(
                    (availability, index) => (
                      <ChatAvailabilityCard
                        key={`${availability.doctor_slug}-${index}`}
                        availability={availability}
                        language={language}
                        doctorName={
                          messages
                            .flatMap((item) => item.searches ?? [])
                            .flatMap((search) => search.doctors)
                            .find(
                              (doctor) =>
                                doctor.slug === availability.doctor_slug,
                            )?.full_name
                        }
                      />
                    ),
                  )}
                {message.role === "assistant" &&
                  message.id !== typingId &&
                  message.booking_proposals?.map((proposal, index) => (
                    <ChatBookingProposalCard
                      key={`${proposal.doctor_id}-${proposal.startAt}-${index}`}
                      proposal={proposal}
                      isLatest={
                        message.id === latestProposalMessage?.id &&
                        index + 1 === message.booking_proposals?.length
                      }
                      language={language}
                      accountId={accountId}
                      outcome={message.booking_outcomes?.[String(index)]}
                      onOutcome={(outcome) =>
                        setMessages((previous) =>
                          previous.map((item) =>
                            item.id === message.id
                              ? {
                                  ...item,
                                  booking_outcomes: {
                                    ...item.booking_outcomes,
                                    [String(index)]: outcome,
                                  },
                                }
                              : item,
                          ),
                        )
                      }
                    />
                  ))}
              </div>
            ))}
            {isPending && (
              <div
                role="status"
                className="flex items-center gap-2 self-start rounded-2xl bg-card px-4 py-3 text-sm text-muted-foreground shadow-panel"
              >
                <LoaderCircle
                  aria-hidden="true"
                  className="size-4 animate-spin motion-reduce:animate-none"
                />
                {de ? "Docvia AI denkt nach…" : "Docvia AI is thinking…"}
              </div>
            )}
            {error && (
              <p
                role="alert"
                className="rounded-xl bg-card px-4 py-3 text-sm text-destructive"
              >
                {error}
              </p>
            )}
          </div>
        </div>
      )}

      <form
        className="mx-auto w-full max-w-6xl shrink-0 px-1 pb-1 sm:px-6 lg:px-10"
        onSubmit={(event) => {
          event.preventDefault();
          void sendMessage(draft);
        }}
      >
        <div className="flex items-center gap-2 sm:gap-4">
          <Button
            type="button"
            size="icon"
            aria-label={de ? "Chat löschen" : "Clear chat"}
            title={de ? "Chat löschen" : "Clear chat"}
            disabled={bookingPending}
            onClick={() => {
              activeRequest.current?.abort();
              activeRequest.current = null;
              finishTyping();
              followLatest.current = true;
              lastScrollTop.current = 0;
              clearSavedChat(accountId);
              setIsPending(false);
              setError("");
              setMessages([]);
              setDraft("");
              inputRef.current?.focus({ preventScroll: true });
            }}
            className="size-11 rounded-full sm:size-11"
          >
            <Broom aria-hidden="true" className="size-5 sm:size-5" />
          </Button>
          <label htmlFor="assistant-message" className="sr-only">
            {de ? "Ihre Frage" : "Your question"}
          </label>
          <Textarea
            ref={inputRef}
            id="assistant-message"
            value={draft}
            readOnly={isBusy}
            rows={1}
            maxLength={2000}
            placeholder={
              de ? "Stellen Sie hier Ihre Frage…" : "Type your question here..."
            }
            aria-describedby="assistant-demo-notice"
            className="max-h-24 min-h-11 min-w-0 resize-none rounded-3xl border-0 bg-card px-5 py-3 sm:min-h-12 sm:px-6"
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (
                event.key === "Enter" &&
                !event.shiftKey &&
                !event.nativeEvent.isComposing
              ) {
                event.preventDefault();
                if (!event.repeat) void sendMessage(draft);
              }
            }}
          />
          <Button
            type="submit"
            size="icon"
            aria-label={de ? "Nachricht senden" : "Send message"}
            title={de ? "Nachricht senden" : "Send message"}
            disabled={isBusy || !draft.trim()}
            className="size-11 rounded-full sm:size-11"
          >
            <Send aria-hidden="true" className="size-5 sm:size-5" />
          </Button>
        </div>
        <p
          id="assistant-demo-notice"
          className="mt-2 text-center text-xs text-muted-foreground"
        >
          {de
            ? "KI kann Fehler machen. Arztprofile und Beispielstatistiken sind Demodaten."
            : "AI can make mistakes. Doctor profiles and seeded statistics are demo data."}
        </p>
      </form>
    </section>
  );
}
