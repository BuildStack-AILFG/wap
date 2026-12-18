"use client";

import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { MARKETING } from "@/lib/marketing/designTokens";
import { Reveal, SplitWords } from "@/components/landing/Reveal";

const INDUSTRIES: { title: string; description: string; image: string }[] = [
  { title: "Banking & Finance", description: "Automate secure updates and support with WhatsApp Business.", image: "/images/site/industries/photos/banking-finance.jpg" },
  { title: "Travel & Tourism", description: "Fast-track bookings, share details, and set up 24/7 automated FAQs.", image: "/images/site/industries/photos/travel-tourism.jpg" },
  { title: "Beauty & Cosmetics", description: "See how top brands acquire, convert, and engage shoppers on WhatsApp.", image: "/images/site/industries/photos/beauty-cosmetics.jpg" },
  { title: "Education", description: "Get more enrollments for your courses and keep students informed automatically.", image: "/images/site/industries/photos/education.jpg" },
  { title: "Spas & Salons", description: "Grow your spa & salon business through scheduling, payments, and reminders.", image: "/images/site/industries/photos/spas-salons.jpg" },
  { title: "E-commerce", description: "Scale up your D2C brand with catalog sharing and order updates on chat.", image: "/images/site/industries/photos/ecommerce.jpg" },
  { title: "Restaurant & Food Businesses", description: "Streamline orders, payments, menu sharing, and more.", image: "/images/site/industries/photos/restaurant-food.jpg" },
  { title: "Health & Wellness", description: "Improve patient experiences with automated appointment bookings and updates.", image: "/images/site/industries/photos/health-wellness.jpg" },
  { title: "Home Decor & Furnishing", description: "Boost your home decor business through catalog-driven WhatsApp commerce.", image: "/images/site/industries/photos/home-decor.jpg" },
  { title: "Marketing Agencies", description: "Help your clients stand out and manage every account from one platform.", image: "/images/site/industries/photos/marketing-agencies.jpg" },
  { title: "Automotive Industry", description: "From promotions to service bookings, make communication simple and seamless.", image: "/images/site/industries/photos/automotive.jpg" },
  { title: "Real Estate", description: "Acquire, engage, convert prospects, and retain customers effortlessly.", image: "/images/site/industries/photos/real-estate.jpg" },
  { title: "Freelancers & Consultants", description: "Create personalized customer journeys and manage every client effortlessly.", image: "/images/site/industries/photos/freelancer-consultants.jpg" },
];

export default function IndustriesGridSection() {
  return (
    <section id="industries" className={`${MARKETING.section} bg-black`}>
      <div className={MARKETING.container}>
        <div className="mx-auto max-w-2xl text-center">
          <p className={MARKETING.overline}>Industries</p>
          <h2 className={`${MARKETING.h2} mt-3`}><SplitWords text="Built for Any Industry" /></h2>
        </div>

        <div className="mt-12 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {INDUSTRIES.map(({ title, description, image }, i) => (
            <Reveal key={title} delay={(i % 3) * 110} className="h-full">
            <Link
              href="#contact"
              className="group relative flex min-h-[340px] flex-col justify-end overflow-hidden rounded-2xl border border-white/10 bg-black transition-shadow duration-500 hover:shadow-[0_18px_40px_rgba(0,0,0,0.35)]"
            >
              <img
                src={image}
                alt={title}
                className="absolute inset-0 h-full w-full object-cover transition-transform duration-700 ease-out group-hover:scale-105"
                loading="lazy"
              />
              <div className="absolute inset-0 bg-gradient-to-t from-black via-black/55 to-black/5" aria-hidden="true" />
              <div className="relative p-5 transition-transform duration-500 ease-out group-hover:-translate-y-1">
                <h3 className="text-[16px] font-bold text-white">{title}</h3>
                <p className="mt-1 text-[13px] leading-snug text-white/75">{description}</p>
                <span className="mt-2 inline-flex items-center gap-1 text-[13px] font-semibold text-white underline underline-offset-4">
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
