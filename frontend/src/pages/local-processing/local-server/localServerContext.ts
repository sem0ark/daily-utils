import { createContext, useContext } from "react";

import type { LocalServerDetails } from "./types";

export interface LocalServerDiscovery {
  isAvailable: boolean;
  processors: string[];
  details: LocalServerDetails;
}

export const LocalServerContext = createContext<LocalServerDiscovery>({
  isAvailable: false,
  processors: [],
  details: {},
});

export function useLocalServerDiscovery() {
  return useContext(LocalServerContext);
}
