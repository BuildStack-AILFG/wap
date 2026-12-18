import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { MARKETING } from "@/lib/marketing/designTokens";
import { Reveal, SplitWords } from "@/components/landing/Reveal";

const HUBS = [
  {
    tag: "Automate",
    title: "Reply & Qualify Automatically",
    description: "No-code chat flows greet, answer FAQs, and qualify every WhatsApp conversation instantly.",
    href: "#features",
    image: "/images/site/hubs/automate.jpg",
    alt: "Automated WhatsApp reply and qualification dashboard",
  },
  {
    tag: "Broadcast",
    title: "Reach Thousands in One Click",
    description: "Send approved template campaigns to your whole contact list, segmented and scheduled.",
    href: "#features",
    image: "/images/site/hubs/broadcast.jpg",
    alt: "Broadcasting WhatsApp messages to thousands of contacts in one click",
  },
  {
    tag: "Support",
    title: "Never Miss a Message",
    description: "A shared team inbox for WhatsApp with assignment, read receipts, and internal notes.",
    href: "#features",
    image: "/images/site/hubs/support.jpg",
    alt: "Shared WhatsApp support inbox",
  },
];

export default function ProductHubsSection() {
  return (
    <section id="hubs" className={MARKETING.section}>
      <div className={MARKETING.container}>
        <div className="mx-auto max-w-2xl text-center">
          <p className={MARKETING.overline}>Everything You Need</p>
          <h2 className={`${MARKETING.h2} mt-3`}><SplitWords text="Everything You Need to Win on WhatsApp" /></h2>
          <p className={`${MARKETING.body} mt-4`}>
            TalkForGrow is a full automation engine built only for WhatsApp Business — no bloated CRM, no unrelated channels.
          </p>
        </div>

        <div className="mt-12 grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {HUBS.map((hub, i) => (
            <Reveal key={hub.tag} delay={i * 120} className="h-full">
            <div
              className="group relative flex min-h-[400px] flex-col justify-end overflow-hidden rounded-2xl border border-white/10 bg-black transition-shadow duration-500 hover:shadow-[0_18px_40px_rgba(0,0,0,0.35)]"
            >
              <img
                src={hub.image}
                alt={hub.alt}
                className="absolute inset-0 h-full w-full object-cover transition-transform duration-700 ease-out group-hover:scale-105"
                loading="lazy"
              />
              <div className="absolute inset-0 bg-gradient-to-t from-black via-black/55 to-black/5" aria-hidden="true" />
              <div className="relative flex flex-1 flex-col p-6 transition-transform duration-500 ease-out group-hover:-translate-y-1">
                <p className="text-[11px] font-bold uppercase tracking-[0.14em] text-brand-soft">{hub.tag}</p>
                <h3 className="mt-2 text-[18px] font-bold leading-snug text-white">{hub.title}</h3>
                <p className="mt-2 flex-1 text-[14px] leading-relaxed text-white/75">{hub.description}</p>
                <Link
                  href={hub.href}
                  className="group/link mt-4 inline-flex items-center gap-1.5 text-[14px] font-semibold text-white underline underline-offset-4"
                >
                  Learn More
                  <ArrowRight className="h-4 w-4 transition-transform group-hover/link:translate-x-0.5" />
                </Link>
              </div>
            </div>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}
