"use client";

import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";

/** Reports true once the element has scrolled into view. Runs once, then disconnects. */
function useInView<T extends Element>(threshold = 0.15) {
  const ref = useRef<T>(null);
  const [inView, setInView] = useState(false);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const io = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setInView(true);
          io.disconnect();
        }
      },
      { threshold, rootMargin: "0px 0px -8% 0px" },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [threshold]);

  return { ref, inView };
}

const HIDDEN = "opacity-0 translate-y-8";
const SHOWN = "opacity-100 translate-y-0";
// Reveal drops the transform once shown, so position:fixed children are not trapped inside it.
const REVEALED = "opacity-100";
// Only opacity and transform: they run on the GPU. Animating blur or transition-all repaints on every frame and makes scrolling lag on phones.
const MOTION_SAFE = "transition-[opacity,transform] duration-700 ease-out motion-reduce:transition-none motion-reduce:opacity-100 motion-reduce:translate-y-0";

/** Fades and rises a block into view when it scrolls in. `delay` staggers siblings. */
export function Reveal({ children, delay = 0, className = "" }: { children: ReactNode; delay?: number; className?: string }) {
  const { ref, inView } = useInView<HTMLDivElement>();
  return (
    <div
      ref={ref}
      style={{ transitionDelay: `${delay}ms` }}
      className={`${MOTION_SAFE} ${inView ? REVEALED : HIDDEN} ${className}`}
    >
      {children}
    </div>
  );
}

/** Splits a heading into words that rise in one after another when it scrolls into view. */
export function SplitWords({ text, step = 70 }: { text: string; step?: number }) {
  const { ref, inView } = useInView<HTMLSpanElement>(0.4);
  const words = text.split(" ");
  return (
    <span ref={ref} className="inline">
      {words.map((word, i) => (
        <Fragment key={`${word}-${i}`}>
          <span className="inline-block">
            <span
              className={`inline-block ${MOTION_SAFE} ${inView ? SHOWN : "opacity-0 translate-y-[0.6em]"}`}
              style={{ transitionDelay: `${i * step}ms` }}
            >
              {word}
            </span>
          </span>
          {i < words.length - 1 ? " " : null}
        </Fragment>
      ))}
    </span>
  );
}
