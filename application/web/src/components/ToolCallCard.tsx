import type { ToolEvent } from "../types";

interface Props {
  event: ToolEvent;
}

export function formatToolInput(input: unknown): string {
  if (input === undefined || input === null) {
    return "(매개변수 없음)";
  }
  if (typeof input === "object" && !Array.isArray(input)) {
    const keys = Object.keys(input as Record<string, unknown>);
    if (keys.length === 0) {
      return "(매개변수 없음 — 기본값 사용)";
    }
  }
  return JSON.stringify(input, null, 2);
}

/** Make tool result / info payloads readable across multiple lines. */
export function formatToolPayload(data: string | undefined): string {
  if (!data) return "";

  try {
    const parsed = JSON.parse(data) as unknown;
    if (Array.isArray(parsed)) {
      const texts = parsed
        .filter(
          (block): block is { type: string; text: string } =>
            !!block &&
            typeof block === "object" &&
            (block as { type?: unknown }).type === "text" &&
            typeof (block as { text?: unknown }).text === "string",
        )
        .map((block) => block.text);
      if (texts.length > 0) {
        return texts.join("\n\n");
      }
    }
    return JSON.stringify(parsed, null, 2);
  } catch {
    // Python-style repr often embeds literal \n / \t escape sequences.
    return data.replace(/\\n/g, "\n").replace(/\\t/g, "\t");
  }
}

function inputAsRecord(input: unknown): Record<string, unknown> | undefined {
  if (input && typeof input === "object" && !Array.isArray(input)) {
    return input as Record<string, unknown>;
  }
  if (typeof input !== "string" || !input.trim()) return undefined;
  try {
    const parsed = JSON.parse(input) as unknown;
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
  } catch {
    const match = input.match(/"(?:skill_name|skillName|skill)"\s*:\s*"([^"]+)"/);
    if (match?.[1]?.trim()) return { skill_name: match[1].trim() };
  }
  return undefined;
}

/** Prefer explicit skillName, then fall back to get_skill_instructions input. */
export function skillNameFromEvent(event: ToolEvent): string | undefined {
  if (event.skillName) return event.skillName;
  if (event.tool !== "get_skill_instructions") return undefined;
  const record = inputAsRecord(event.input);
  if (!record) return undefined;
  for (const key of ["skill_name", "skill", "name", "skillName"]) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  const plugin = record.plugin_name ?? record.pluginName;
  if (typeof plugin === "string" && plugin.trim() && plugin.trim() !== "base") {
    return plugin.trim();
  }
  return undefined;
}

/** Hide SKILL.md bodies in the UI; the model still receives the full ToolMessage. */
function formatSkillInstructionsResult(skillName?: string): string {
  return skillName
    ? `${skillName} 지침을 로드했습니다.`
    : "스킬 지침을 로드했습니다.";
}

/** `Tools: {name}` or `Tools: {name} ({label})`. */
function formatToolLabel(
  tool?: string,
  mcpServer?: string,
  skillName?: string,
): string {
  if (!tool) return "Tools";
  if (mcpServer) return `Tools: ${tool} (${mcpServer})`;
  if (skillName) return `Tools: ${tool} (${skillName})`;
  return `Tools: ${tool}`;
}

function formatToolResultLabel(
  tool?: string,
  mcpServer?: string,
  skillName?: string,
): string {
  if (!tool) return "Tool result";
  if (mcpServer) return `Tool result: ${tool} (${mcpServer})`;
  if (skillName) return `Tool result: ${tool} (${skillName})`;
  return `Tool result: ${tool}`;
}

export function ToolCallCard({ event }: Props) {
  const skillName = skillNameFromEvent(event);
  if (event.type === "tool") {
    return (
      <details className="tool-card">
        <summary>{formatToolLabel(event.tool, event.mcpServer, skillName)}</summary>
        <pre>{formatToolInput(event.input)}</pre>
      </details>
    );
  }
  if (event.type === "tool_result") {
    const payload =
      event.tool === "get_skill_instructions"
        ? formatSkillInstructionsResult(skillName)
        : formatToolPayload(event.data);
    return (
      <details className="tool-card">
        <summary>
          {formatToolResultLabel(event.tool, event.mcpServer, skillName)}
        </summary>
        <pre>{payload}</pre>
      </details>
    );
  }
  return (
    <details className="tool-card">
      <summary>Info</summary>
      <pre>{formatToolPayload(event.data)}</pre>
    </details>
  );
}
