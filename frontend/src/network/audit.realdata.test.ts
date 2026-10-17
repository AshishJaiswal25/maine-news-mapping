/**
 * The real payload through the real counting code, against ground truth that
 * scripts/audit_network_counts.py computes from the database. Skipped unless
 * AUDIT_TRUTH is set; run it with scripts/audit_network_counts.sh.
 *
 * For each filter scenario it checks every node's count, the stories in view,
 * each Topics row and column, the counts beside the filters, the flow view's
 * county and town totals, and the drawer's story list for four places.
 */

import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import type { NetworkData } from "../api/types";
import {
  DEFAULT_CONTROLS,
  type NetworkControls,
  buildGraph,
  buildTopicMatrix,
  facetCounts,
} from "./graph";
import { buildFlow } from "./flow";

const TRUTH = process.env.AUDIT_TRUTH;
const API = process.env.MNEM_AUDIT_API ?? "http://127.0.0.1:8765";

interface Scenario {
  only_outlet?: string;
  only_topic?: string;
  counties?: string[];
  mentions?: boolean;
  scopes?: string[];
  min?: number;
  statewide?: boolean;
  hide_topics?: string[];
}

function controlsFor(sc: Scenario, data: NetworkData): NetworkControls {
  const c: NetworkControls = structuredClone(DEFAULT_CONTROLS);
  if (sc.only_outlet)
    c.outlets.hidden = data.outlets.map((o) => o.domain).filter((d) => d !== sc.only_outlet);
  if (sc.only_topic)
    c.hiddenTopics = data.topics.map((t) => t.id).filter((t) => t !== sc.only_topic);
  if (sc.hide_topics) c.hiddenTopics = sc.hide_topics;
  if (sc.counties) c.counties = sc.counties;
  if (sc.mentions) c.links.mentions = true;
  if (sc.scopes) for (const scope of sc.scopes) c.links.scopes[scope as keyof typeof c.links.scopes] = true;
  if (sc.min) c.links.minStories = sc.min;
  if (sc.statewide === false) c.outlets.statewide = false;
  return c;
}

if (!TRUTH) {
  describe.skip("network counts against the database", () => {
    it("needs AUDIT_TRUTH; run scripts/audit_network_counts.sh", () => undefined);
  });
} else describe("network counts against the database", async () => {
  const { scenarios, truth } = JSON.parse(readFileSync(TRUTH, "utf8"));
  const data: NetworkData = await (await fetch(`${API}/news/network`)).json();
  const index = new Map((data.story_ids ?? []).map((id, i) => [id, i]));

  for (const name of Object.keys(truth)) {
    it(name, async () => {
      const expected = truth[name];
      const controls = controlsFor(scenarios[name], data);
      const graph = buildGraph(data, controls);
      expect(graph.stats.stories).toBe(expected.stories);
      const shown = Object.fromEntries(
        graph.nodes.filter((n) => n.value > 0).map((n) => [n.id, n.value]),
      );
      expect(shown).toEqual(expected.nodes);

      const matrix = buildTopicMatrix(data, controls, graph);
      for (const row of matrix.rows) expect(row.total).toBe(expected.nodes[row.outlet.id]);
      expect(matrix.columns.reduce((sum, c) => sum + c.inScope, 0)).toBe(expected.stories);

      const countyNames = Object.fromEntries(
        data.places.filter((p) => p.kind === "county").map((p) => [p.geoid, p.name]),
      );
      const byCounty = buildFlow(data, controls, countyNames, graph);
      expect(Object.fromEntries(byCounty.counties.map((c) => [c.geoid, c.total]))).toEqual(
        expected.flow_counties,
      );
      const townControls = { ...controls, flow: { ...controls.flow, unit: "town" as const } };
      const byTown = buildFlow(data, townControls, countyNames, buildGraph(data, townControls));
      expect(Object.fromEntries(byTown.counties.map((c) => [c.geoid, c.total]))).toEqual(
        expected.flow_towns,
      );

      const facets = facetCounts(data, controls);
      for (const node of graph.nodes)
        if (node.kind === "outlet") expect(facets.outlets.get(node.id)).toBe(node.value);
      for (const [topic, n] of Object.entries(expected.topics as Record<string, number>))
        expect(facets.topics.get(topic)).toBe(n);

      for (const [placeId, groups] of Object.entries(expected.places as Record<string, string[]>)) {
        const params = new URLSearchParams({
          geoid: placeId.slice(2),
          view: "about",
          include_mentioned: String(controls.links.mentions),
          limit: "1000",
          all_scopes: "true",
        });
        const res = await (await fetch(`${API}/news/stories?${params}`)).json();
        const inView = graph.groupsOf.get(placeId)!;
        const listed = res.stories
          .map((s: { group_id: string }) => s.group_id)
          .filter((id: string) => inView.has(index.get(id)!))
          .sort();
        expect(listed).toEqual(groups);
      }
    });
  }
});
