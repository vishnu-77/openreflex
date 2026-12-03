/** Total PyPI downloads from pepy.tech, linked to the project's pepy page. */
export function DownloadsBadge({ className = "" }: { className?: string }) {
  return (
    <a
      href="https://pepy.tech/projects/openreflex"
      target="_blank"
      rel="noopener noreferrer"
      className={`inline-flex ${className}`}
    >
      {/* eslint-disable-next-line @next/next/no-img-element -- a remote SVG badge in a static export */}
      <img
        src="https://api.pepy.tech/personalized-badge/openreflex?period=total&units=none&left_text=PyPI%20downloads"
        alt="View total OpenReflex PyPI downloads on Pepy"
        height={20}
        loading="lazy"
      />
    </a>
  );
}
