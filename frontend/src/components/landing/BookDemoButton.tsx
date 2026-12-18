import { SITE } from "@/lib/site/config";

/**
 * Floating "Send Hi" call to action. Opens a WhatsApp chat with the company number,
 * with "Hi" already typed. Shown as a brand-green pill with the text "Send Hi".
 */
export default function BookDemoButton({ aboveChat = false }: { aboveChat?: boolean }) {
  const digits = SITE.whatsappNumber.replace(/\D/g, "");
  if (digits.length < 8) return null;

  return (
    <div
      className={`fixed right-5 z-40 flex flex-col items-end gap-1.5 ${aboveChat ? "bottom-[40px]" : "bottom-6 sm:bottom-8"}`}
    >
      <a
        href={`https://wa.me/${digits}?text=${encodeURIComponent("Hi")}`}
        target="_blank"
        rel="noopener noreferrer"
        aria-label="Send Hi on WhatsApp"
        title="Send Hi on WhatsApp"
        className="flex h-14 items-center justify-center rounded-full px-6 text-[16px] font-bold text-white shadow-[0_8px_24px_rgba(0,0,0,0.3)] transition hover:-translate-y-0.5 hover:brightness-110"
        style={{ backgroundColor: "#00926B", color: "#FFFFFF" }}
      >
        Send Hi
      </a>
    </div>
  );
}
