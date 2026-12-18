"use client";

import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { MARKETING } from "@/lib/marketing/designTokens";
import { Reveal, SplitWords } from "@/components/landing/Reveal";

const SUB_NAV = [
  { label: "Features", href: "#features" },
  { label: "AI Suite", href: "#ai-suite" },
  { label: "Why us?", href: "#why-us" },
  { label: "Industries", href: "#industries" },
  { label: "Integrations", href: "#integrations" },
  { label: "Success Stories", href: "#success-stories" },
];

const CAPABILITIES = [
  {
    tag: "AI Agent",
    title: "Turn Conversations into Sales with AI",
    description: "Deploy an AI agent that answers queries, qualifies leads, and recommends products like a human would.",
    href: "#ai-suite",
    image: "/images/site/capabilities/ai-agent.jpg",
  },
  {
    tag: "Automation",
    title: "Launch WhatsApp Chatbots in Minutes",
    description: "Automate up to 80% of queries with an easy, drag-and-drop, no-code chatbot builder.",
    href: "#features",
    image: "/images/site/capabilities/automation.jpg",
  },
  {
    tag: "Marketing",
    title: "Broadcast Messages to Thousands in One Click",
    description: "Scale your business communication effortlessly and reach every contact in a single send.",
    href: "#features",
    image: "/images/site/capabilities/marketing.jpg",
  },
  {
    tag: "Support",
    title: "Streamline Queries, Boost Efficiency",
    description: "Manage every WhatsApp query with a shared inbox — assignment, notes, and zero missed messages.",
    href: "#features",
    image: "/images/site/capabilities/support.jpg",
  },
  {
    tag: "Commerce",
    title: "Bills, Payments & Catalogs in One Chat",
    description: "Share catalogs, collect payments, and confirm orders — all without leaving the conversation.",
    href: "#features",
    image: "/images/site/capabilities/commerce.jpg",
  },
  {
    tag: "Analytics",
    title: "Campaign & Team Analytics",
    description: "Track team performance, measure impact, and optimize campaigns with real-time insights.",
    href: "#features",
    image: "/images/site/capabilities/analytics.jpg",
  },
];

export default function CapabilitiesGridSection() {
  return (
    <section id="features" className={MARKETING.section}>
      <div className={MARKETING.container}>
        <div className="flex flex-wrap items-center justify-center gap-x-2 gap-y-2 border-b border-white/10 pb-6">
          {SUB_NAV.map((item) => (
            <a
              key={item.label}
              href={item.href}
              className="rounded-full px-4 py-1.5 text-[13px] font-semibold text-white/60 transition-colors hover:bg-brand/15 hover:text-brand-soft"
            >
              {item.label}
            </a>
          ))}
        </div>

        <div className="mx-auto mt-10 max-w-2xl text-center">
          <p className={MARKETING.overline}>Power-Packed Suite</p>
          <h2 className={`${MARKETING.h2} mt-3`}><SplitWords text="Powerful Capabilities That Maximize Your Reach" /></h2>
        </div>

        <div className="mt-12 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {CAPABILITIES.map(({ tag, title, description, href, image }, i) => (
            <Reveal key={title} delay={(i % 3) * 110} className="h-full">
            <Link
              href={href}
              className="group relative flex min-h-[400px] flex-col justify-end overflow-hidden rounded-2xl border border-white/10 bg-black transition-shadow duration-500 hover:shadow-[0_18px_40px_rgba(0,0,0,0.35)]"
            >
              <img
                src={image}
                alt=""
                aria-hidden="true"
                className="absolute inset-0 h-full w-full object-cover transition-transform duration-700 ease-out group-hover:scale-105"
                loading="lazy"
              />
              <div className="absolute inset-0 bg-gradient-to-t from-black via-black/55 to-black/5" aria-hidden="true" />
              <div className="relative p-6 transition-transform duration-500 ease-out group-hover:-translate-y-1">
                <p className="text-[11px] font-bold uppercase tracking-[0.14em] text-brand-soft">{tag}</p>
                <h3 className="mt-2 text-[17px] font-bold leading-snug text-white">{title}</h3>
                <p className="mt-2 text-[13.5px] leading-relaxed text-white/75">{description}</p>
                <span className="mt-4 inline-flex items-center gap-1.5 text-[13px] font-semibold text-white underline underline-offset-4">
                  Learn More
                  <ArrowRight className="h-3.5 w-3.5 transition-transform duration-300 group-hover:translate-x-1" />
                </span>
              </div>
            </Link>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}
