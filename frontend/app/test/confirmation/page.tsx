import type { Metadata } from "next";

import { BrandLogo } from "@/components/brand-logo";
import { InboxTestConfirmation } from "@/components/inbox-test-confirmation";

export const metadata: Metadata = { title: "Inbox test confirmation" };

export default function InboxTestConfirmationPage() {
  return (
    <main className="page-shell grid min-h-screen place-items-center px-5 py-8 text-ink">
      <section aria-labelledby="confirmation-title" className="card w-full max-w-md p-7 sm:p-9">
        <BrandLogo tagline="Inbox test" />
        <h1 id="confirmation-title" className="display-font mt-8 text-3xl font-bold tracking-tight">
          Test link opened
        </h1>
        <InboxTestConfirmation />
      </section>
    </main>
  );
}
