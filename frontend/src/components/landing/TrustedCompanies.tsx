import { MetaIcon } from "@/components/icons/IntegrationBrandIcons";
import { WhatsAppIcon } from "@/components/icons/BrandIcons";

const TRUSTED_COMPANIES = ["Scaledesk technology", "Homies4u", "Pistons Garage", "PMKR", "CXO", "Moodli"];

export default function TrustedCompanies() {
  return (
    <section className="relative bg-black pt-4 pb-10 sm:pt-5 sm:pb-12">
      <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
        <div className="flex flex-wrap items-center justify-center gap-x-10 gap-y-4 sm:gap-x-14 lg:gap-x-16 xl:gap-x-20">
          {TRUSTED_COMPANIES.map((name) => (
            <span
              key={name}
              className="text-[15px] sm:text-[17px] font-semibold tracking-[-0.02em] text-white/70 select-none"
              style={{ fontFamily: "var(--font-plus-jakarta)" }}
            >
              {name}
            </span>
          ))}
        </div>
        <div className="mt-8 grid overflow-hidden rounded-xl border border-white/10 text-center sm:grid-cols-2">
          <div className="flex items-center justify-center gap-2.5 px-6 py-4 text-[15px] font-semibold" style={{ backgroundColor: "#FFFFFF", color: "#0B1F1A" }}><span style={{ color: "#0867E0" }} className="flex"><MetaIcon className="h-5 w-5" /></span>Meta Tech Provider</div>
          <div className="flex items-center justify-center gap-2.5 px-6 py-4 text-[15px] font-semibold" style={{ backgroundColor: "#00926B", color: "#FFFFFF" }}><span style={{ color: "#FFFFFF" }} className="flex"><WhatsAppIcon className="h-5 w-5" /></span>Powered by Official WhatsApp Business API</div>
        </div>
      </div>
    </section>
  );
}
