import { describe, expect, it } from "vitest";

import { ApiError, describeFailure, parseSse, retrying } from "./client";

describe("retrying a request", () => {
  it("tries again when the server never answered, and returns the first success", async () => {
    let calls = 0;
    const value = await retrying(
      async () => {
        calls += 1;
        if (calls < 3) throw new TypeError("Failed to fetch");
        return "stories";
      },
      { delayMs: 0 },
    );
    expect(value).toBe("stories");
    expect(calls).toBe(3);
  });

  it("tries again on a 5xx, and gives up after the last try", async () => {
    let calls = 0;
    const request = retrying(
      async () => {
        calls += 1;
        throw new ApiError("Request failed (502)", 502);
      },
      { tries: 3, delayMs: 0 },
    );
    await expect(request).rejects.toThrow("Request failed (502)");
    expect(calls).toBe(3);
  });

  it("fails at once on anything the server refused on purpose", async () => {
    let calls = 0;
    const request = retrying(
      async () => {
        calls += 1;
        throw new ApiError("geoid does not match the pattern", 422);
      },
      { delayMs: 0 },
    );
    await expect(request).rejects.toThrow("geoid");
    expect(calls).toBe(1);
  });
});

describe("describing a failed request", () => {
  const plain = "The map's server didn't answer. It may be starting up; try again in a minute.";

  it("keeps the server's own reason", () => {
    expect(describeFailure(new ApiError("No boundary set. Run: python main.py geo fetch", 503))).toBe(
      "No boundary set. Run: python main.py geo fetch",
    );
    expect(describeFailure(new ApiError("geoid does not match the pattern", 422))).toBe(
      "geoid does not match the pattern",
    );
  });

  it("says it plainly when there was no answer or no reason", () => {
    expect(describeFailure(new TypeError("Failed to fetch"))).toBe(plain);
    expect(describeFailure(new ApiError("Request failed (502)", 502))).toBe(plain);
  });
});

describe("reading server-sent events", () => {
  it("returns complete events and keeps a partial one for the next chunk", () => {
    const { events, rest } = parseSse(
      'event: step\ndata: {"label":"Comparing Bangor and Lewiston"}\n\nevent: ans',
    );
    expect(events).toEqual([{ event: "step", data: '{"label":"Comparing Bangor and Lewiston"}' }]);
    expect(rest).toBe("event: ans");
  });

  it("drops keep-alive comments", () => {
    const { events } = parseSse(': keepalive\n\nevent: step\ndata: {"label":"x"}\n\n');
    expect(events).toEqual([{ event: "step", data: '{"label":"x"}' }]);
  });

  it("reads an event split across chunks once it is whole", () => {
    let buffer = "";
    const seen: string[] = [];
    for (const chunk of ['event: answer\nda', 'ta: {"cached":true}', "\n\n"]) {
      const { events, rest } = parseSse(buffer + chunk);
      buffer = rest;
      seen.push(...events.map((e) => `${e.event} ${e.data}`));
    }
    expect(seen).toEqual(['answer {"cached":true}']);
  });
});
