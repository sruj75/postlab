const PATHS = {
  start: "M4 7h9M17 7h3M4 17h3M11 17h9M17 7a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM11 17a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z",
  jobs: "M4 5v15h16M7 9c3 0 3 7 6 7s3-2 6-2",
  network: "M9 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM3 19c0-3 2.7-5 6-5s6 2 6 5M16 5.3a3 3 0 0 1 0 5.4M18 14.5c1.8.7 3 2.3 3 4.5",
  share: "M12 15V4M8 8l4-4 4 4M5 13v6h14v-6",
  mac: "M5 5h14v10H5zM2.5 18.5h19",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  back: "M19 12H5M11 6l-6 6 6 6",
  close: "M6 6l12 12M18 6 6 18",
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
