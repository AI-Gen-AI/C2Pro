/**
 * Test Suite ID: WEB-00-C2P-04
 * Backlog Task: WEB-00
 */
import { describe, expect, it } from "vitest";
import { filterMarketingEvent } from "./marketing-analytics";

const send = (url: string) => filterMarketingEvent({ type: "pageview", url });

describe("WEB-00-C2P-04 marketing analytics filter", () => {
  it.each(["https://www.c2pro.io/", "https://www.c2pro.io/en"])(
    "keeps the public landing %s",
    (url) => {
      expect(send(url)).toEqual({ type: "pageview", url });
    },
  );

  it.each([
    "https://www.c2pro.io/projects/123/documents",
    "https://www.c2pro.io/dashboard",
    "https://www.c2pro.io/sign-in",
    "https://www.c2pro.io/demo/coherence-v1",
    "not-a-url",
  ])("drops %s", (url) => {
    expect(send(url)).toBeNull();
  });

  it("keeps only campaign parameters and removes the fragment", () => {
    expect(
      send(
        "https://www.c2pro.io/?email=ana%40empresa.com&utm_source=linkedin&utm_campaign=piloto#waitlist",
      ),
    ).toEqual({
      type: "pageview",
      url: "https://www.c2pro.io/?utm_source=linkedin&utm_campaign=piloto",
    });
  });

  it.each(["source", "medium", "campaign", "term", "content"])(
    "keeps utm_%s",
    (name) => {
      const url = `https://www.c2pro.io/?utm_${name}=piloto`;

      expect(send(url)).toEqual({ type: "pageview", url });
    },
  );

  it.each([
    "utm_email=ana%40empresa.com",
    "utm_source=ana%40empresa.com",
    "utm_source=ana@empresa.com",
    "utm_source=linkedin&utm_source=ana%40empresa.com",
    "utm_id=ana",
  ])("removes %s", (query) => {
    expect(send(`https://www.c2pro.io/?${query}`)).toEqual({
      type: "pageview",
      url: "https://www.c2pro.io/",
    });
  });
});
