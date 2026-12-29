import React from "react";
import moved from "./moved.json";

/** Settings are shown by topic now, while the pages name them by their groups. */
function getSegments(path) {
  const segments = path.split(" > ");
  for (let end = segments.length; end > 1; end--) {
    const now = moved[segments.slice(0, end).join(" > ")];
    if (now) {
      return [...now.split(" > "), ...segments.slice(end)];
    }
  }
  return segments;
}

export default function NavPath({ path }) {
  const segments = getSegments(path);
  return (
    <span
      style={{
        display: "inline",
        fontSize: "inherit",
        lineHeight: "inherit",
      }}
    >
      {segments.map((seg, i) => (
        <span key={i}>
          {i > 0 && (
            <span
              style={{
                margin: "0 4px",
                color: "var(--ifm-color-emphasis-800)",
              }}
            >
              →
            </span>
          )}
          <strong>{seg}</strong>
        </span>
      ))}
    </span>
  );
}
