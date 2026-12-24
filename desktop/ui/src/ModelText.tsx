import type { ReactNode } from "react";

// **bold**, *italic*, `code`, [text](link) and <link>, inside one line.
const MARKS = /\*\*(?=\S)(.+?)(?<=\S)\*\*|\*(?=\S)([^*\n]+?)(?<=\S)\*|`([^`\n]+)`|\[([^\]\n]+)\]\([^)\s]*\)|<(https?:\/\/[^>\s]+)>/g;

function marked(text: string): ReactNode[] {
  const parts: ReactNode[] = [];
  let from = 0;
  for (const m of text.matchAll(MARKS)) {
    parts.push(text.slice(from, m.index));
    const [whole, bold, italic, code, label, url] = m;
    if (bold) parts.push(<strong key={m.index}>{marked(bold)}</strong>);
    else if (italic) parts.push(<em key={m.index}>{italic}</em>);
    else if (code) parts.push(<code key={m.index}>{code}</code>);
    else parts.push(label ?? url); // never a link: the model wrote it
    from = m.index + whole.length;
  }
  parts.push(text.slice(from));
  return parts;
}

/** What a model answered. Everything it says is text: HTML shows as typed, links don't work. */
export function ModelText({ text }: { text: string }) {
  return <p className="answer">{marked(text)}</p>;
}
