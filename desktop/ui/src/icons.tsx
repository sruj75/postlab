const PATHS = {
  newJob: "M4 7h9M17 7h3M4 17h3M11 17h9M17 7a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM11 17a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z",
  jobs: "M4 5v15h16M7 9c3 0 3 7 6 7s3-2 6-2",
  hosts: "M6 5h12a2 2 0 0 1 2 2v9H4V7a2 2 0 0 1 2-2ZM2 20h20",
  share: "M12 15V4M8 8l4-4 4 4M5 13v6h14v-6",
  selfTest: "M20 12a8 8 0 1 1-16 0 8 8 0 0 1 16 0ZM9 12l2 2 4-4",
};

export function Icon({ name }: { name: keyof typeof PATHS }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" className="icon">
      <path d={PATHS[name]} />
    </svg>
  );
}

export function Laptop() {
  return (
    <svg width="58" height="40" viewBox="0 0 58 40" aria-hidden="true">
      <rect x="9" y="3" width="40" height="27" rx="3" fill="#0a0a0b" stroke="#a1a1a6" />
      <path d="M2 33h54l-4 4H6z" fill="#a1a1a6" />
    </svg>
  );
}
