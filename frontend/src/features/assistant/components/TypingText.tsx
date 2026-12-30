import { useEffect, useLayoutEffect, useMemo, useState } from "react";

export function TypingText({
  text,
  onProgress,
  onComplete,
}: {
  text: string;
  onProgress: () => void;
  onComplete: () => void;
}) {
  // Keep the original whitespace/newlines instead of reconstructing the response.
  const words = useMemo(() => text.match(/\S+\s*|\s+/g) ?? [], [text]);
  const [visibleCount, setVisibleCount] = useState(0);

  useEffect(() => {
    const preference = window.matchMedia("(prefers-reduced-motion: reduce)");
    let frame = 0;
    const started = performance.now();
    const finish = () => {
      cancelAnimationFrame(frame);
      onComplete();
    };
    const tick = (now: number) => {
      const count = Math.min(
        words.length,
        Math.floor(((now - started) * 32) / 1000),
      );
      if (count === words.length) {
        finish();
        return;
      }
      setVisibleCount(count);
      frame = requestAnimationFrame(tick);
    };
    const onPreferenceChange = () => {
      if (preference.matches) finish();
    };
    if (preference.matches || !words.length) finish();
    else frame = requestAnimationFrame(tick);
    preference.addEventListener("change", onPreferenceChange);
    return () => {
      cancelAnimationFrame(frame);
      preference.removeEventListener("change", onPreferenceChange);
    };
  }, [words, onComplete]);

  useLayoutEffect(() => {
    onProgress();
  }, [visibleCount, onProgress]);

  return (
    <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">
      <span aria-hidden="true">
        {words.slice(0, visibleCount).join("") || "\u200b"}
      </span>
      <span className="sr-only">{text}</span>
    </p>
  );
}
