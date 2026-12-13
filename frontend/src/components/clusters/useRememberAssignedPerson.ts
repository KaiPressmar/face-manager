import { useCallback, useEffect, useRef } from "react";

import { personKey } from "../../utils/personNameCore";
import { rememberPerson } from "../../utils/recentPersons";

/**
 * Puts the person of a successful assignment at the top of the name list next time. A person that
 * was just created gets its id only with the next person list, so its name waits for that list.
 */
export function useRememberAssignedPerson(persons: ReadonlyArray<{ id: number; name: string }>) {
  const pendingName = useRef<string>();
  const personsRef = useRef(persons);
  personsRef.current = persons;

  const remember = useCallback((person: number | string) => {
    if (typeof person === "number") {
      rememberPerson(person);
      return;
    }
    const key = personKey(person);
    const known = personsRef.current.find((candidate) => personKey(candidate.name) === key);
    if (known) rememberPerson(known.id);
    else pendingName.current = person;
  }, []);

  useEffect(() => {
    const name = pendingName.current;
    if (!name) return;
    const key = personKey(name);
    const known = persons.find((candidate) => personKey(candidate.name) === key);
    if (!known) return;
    pendingName.current = undefined;
    rememberPerson(known.id);
  }, [persons]);

  return remember;
}
