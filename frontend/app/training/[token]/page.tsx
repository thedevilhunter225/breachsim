import Link from "next/link";
import { redirect } from "next/navigation";

import { BrandLogo } from "@/components/brand-logo";
import { TrainingSimulator } from "@/components/training-simulator";
import { getTrainingToken } from "@/lib/api";

export default async function TrainingPage({ params, searchParams }: {
  params: Promise<{ token: string }>;
  searchParams: Promise<{ entry?: string | string[] }>;
}) {
  const { token } = await params;
  const landing = await getTrainingToken(token);

  if (landing.unavailable) {
    return (
      <main className="page-shell grid min-h-screen place-items-center px-5 py-8 text-ink">
        <section className="card w-full max-w-lg p-7 sm:p-9">
          <BrandLogo tagline="" />
          <h1 className="display-font mt-8 text-3xl font-bold tracking-tight">This link is no longer active</h1>
          <p className="mt-3 leading-relaxed text-muted">
            The link has expired or is unavailable. Ask your administrator for a new link.
          </p>
        </section>
      </main>
    );
  }

  if (landing.entry_redirect_path) {
    const entryRoute = ({ email: "l", sms: "s" } as Record<string, string>)[landing.landing_type];
    const entryPath = `/${entryRoute}/${encodeURIComponent(token)}`;
    if (entryRoute && landing.entry_redirect_path === entryPath && (await searchParams).entry !== landing.landing_type) {
      redirect(entryPath);
    }
  }

  if (landing.assessment_only) {
    if (!landing.sandbox_preview && landing.assessment_entry_path) {
      const entryRoute = { email: "l", qr: "q" }[landing.landing_type];
      const entryPath = `/${entryRoute}/${encodeURIComponent(token)}`;
      if (entryRoute && landing.assessment_entry_path === entryPath && (await searchParams).entry !== landing.landing_type) {
        redirect(entryPath);
      }
    }
    return (
      <main className="page-shell grid min-h-screen place-items-center px-5 py-8 text-ink">
        <section aria-labelledby="assessment-title" className="card w-full max-w-lg p-7 sm:p-9">
          <BrandLogo tagline="" />
          <h1 id="assessment-title" className="display-font mt-8 text-3xl font-bold tracking-tight">
            {landing.sandbox_preview ? "Campaign preview" : "Phishing simulation"}
          </h1>
          <p className="mt-3 leading-relaxed text-muted">
            {landing.sandbox_preview
              ? "Opening this preview has no effect on employee risk scores."
              : "This exercise measures interaction with the link issued to a campaign recipient."}
            {" "}You can close this page.
          </p>
          <nav aria-label="Privacy" className="mt-6 flex flex-wrap gap-x-4 gap-y-2 text-sm text-brand-600">
            {!landing.sandbox_preview && (
              <Link href={`/employee-portal#t=${encodeURIComponent(token)}`} prefetch={false} className="underline underline-offset-2">
                Your privacy and opt-out options
              </Link>
            )}
            <Link href="/legal/privacy" prefetch={false} className="underline underline-offset-2">
              Privacy notice
            </Link>
          </nav>
        </section>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#eef2f6] px-4 py-8 text-[#111827] md:px-6">
      <div className="mx-auto max-w-6xl">
        <TrainingSimulator token={token} landing={landing} />
      </div>
    </main>
  );
}
