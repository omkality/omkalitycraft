import { LikeC4View, type LikeC4ViewId } from "likec4:react";
import { useEffect, useState } from "react";

type Props = {
  viewId: LikeC4ViewId;
  walkthrough: boolean;
};

export default function InteractiveDiagram({ viewId, walkthrough }: Props) {
  const [scheme, setScheme] = useState<"light" | "dark">("dark");

  useEffect(() => {
    const root = document.documentElement;
    const update = () => setScheme(root.dataset.theme === "light" ? "light" : "dark");
    const observer = new MutationObserver(update);
    observer.observe(root, { attributes: true, attributeFilter: ["data-theme"] });
    update();
    return () => observer.disconnect();
  }, []);

  return (
    <LikeC4View
      viewId={viewId}
      colorScheme={scheme}
      browser
      enableNotations
      enableElementDetails
      enableRelationshipDetails
      enableDynamicViewWalkthrough={walkthrough}
    />
  );
}
