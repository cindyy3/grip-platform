// /grips/<id>: reads the id from the URL and hands it to the client-side view.
// Reading the URL happens inside <Suspense> so Next.js can show the loading
// placeholder immediately (Next.js 16 requires this for prerendering).
import { Suspense } from "react";
import GripView from "./GripView";

type Params = PageProps<"/grips/[id]">["params"];

export default function GripPage(props: PageProps<"/grips/[id]">) {
  return (
    <Suspense fallback={<main className="mx-auto w-full max-w-4xl px-6 py-10 text-sm text-neutral-500">Loading…</main>}>
      <GripFromParams params={props.params} />
    </Suspense>
  );
}

async function GripFromParams({ params }: { params: Params }) {
  const { id } = await params;
  return <GripView id={id} />;
}
