/**
 * MediaLink
 *
 * A remote agent attachment, shown as a link instead of loaded inline (see
 * `mediaSource`). Opens in a new tab without a referrer.
 */
const MediaLink = ({ url, label }: { url: string; label: string }) => (
  <a
    href={url}
    target="_blank"
    rel="noopener noreferrer"
    style={{ color: 'var(--cds-link-primary, #0f62fe)', wordBreak: 'break-all' }}
  >
    {label}
  </a>
)

export default MediaLink
