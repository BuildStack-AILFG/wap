"use client";

import { useState } from "react";
import { hasSession } from "@/lib/api";
import { useRouter } from "next/navigation";
import SmoothScroll from "@/components/landing/SmoothScroll";
import LandingNavbar from "@/components/landing/LandingNavbar";
import PremiumHero from "@/components/landing/PremiumHero";
import TrustedCompanies from "@/components/landing/TrustedCompanies";
import ProductHubsSection from "@/components/landing/ProductHubsSection";
import AutomationInActionSection from "@/components/landing/AutomationInActionSection";
import CapabilitiesGridSection from "@/components/landing/CapabilitiesGridSection";
import AICapabilitiesSection from "@/components/landing/AICapabilitiesSection";
import StatsSection from "@/components/landing/StatsSection";
import IntegrationsTeaser from "@/components/landing/IntegrationsTeaser";
import IndustriesGridSection from "@/components/landing/IndustriesGridSection";
import SuccessStoriesSection from "@/components/landing/SuccessStoriesSection";
import LandingCTA from "@/components/landing/LandingCTA";
import FAQSection from "@/components/landing/FAQSection";
import SalesEngineSection from "@/components/landing/SalesEngineSection";
import RevenueCalculator from "@/components/landing/RevenueCalculator";
import ValueStrip from "@/components/landing/ValueStrip";
import ScrollToTopButton from "@/components/landing/ScrollToTopButton";
import BookDemoButton from "@/components/landing/BookDemoButton";
import BookDemoModal from "@/components/landing/BookDemoModal";
import Footer from "@/components/landing/Footer";
import { Reveal } from "@/components/landing/Reveal";

export default function HomeClient({ pricing, startPrice = 799, trialDays = 14 }: { pricing?: React.ReactNode; startPrice?: number; trialDays?: number }) {
  const router = useRouter();
  const [demoOpen, setDemoOpen] = useState(false);

  const handleGetStarted = () => {
    router.push(hasSession() ? "/dashboard" : "/login");
  };

  const handleBookDemo = () => setDemoOpen(true);

  return (
    <SmoothScroll>
      <div id="top" className="min-h-screen overflow-x-hidden bg-black text-white">
        <LandingNavbar />
        <PremiumHero onGetStarted={handleGetStarted} onBookDemo={handleBookDemo} />
        <Reveal><TrustedCompanies /></Reveal>
        <ProductHubsSection />
        <Reveal><AutomationInActionSection /></Reveal>
        <Reveal><SalesEngineSection /></Reveal>
        <CapabilitiesGridSection />
        <Reveal><AICapabilitiesSection onGetStarted={handleGetStarted} onBookDemo={handleBookDemo} /></Reveal>
        <Reveal><StatsSection /></Reveal>
        <Reveal><RevenueCalculator startPrice={startPrice} /></Reveal>
        <Reveal><IntegrationsTeaser /></Reveal>
        <IndustriesGridSection />
        <Reveal><SuccessStoriesSection /></Reveal>
        <Reveal><ValueStrip startPrice={startPrice} trialDays={trialDays} /></Reveal>
        <Reveal>{pricing}</Reveal>
        <Reveal><FAQSection onBookDemo={handleBookDemo} /></Reveal>
        <Reveal><LandingCTA onGetStarted={handleGetStarted} onBookDemo={handleBookDemo} /></Reveal>
        <Footer />
        <ScrollToTopButton />
        <BookDemoButton aboveChat />
        <BookDemoModal open={demoOpen} onClose={() => setDemoOpen(false)} />
      </div>
    </SmoothScroll>
  );
}
