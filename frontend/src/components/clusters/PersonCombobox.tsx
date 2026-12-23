import { Icon } from "../shared/Icon";
import "../shared/SearchField.css";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import {
  isExactPersonMatch,
  orderWithRecent,
  personKey,
  searchPersons,
} from "../../utils/personNameCore";
import { recentPersonIds } from "../../utils/recentPersons";

/** A selectable person. `name` is the unique full name and the identity key. */
export interface PersonOption {
  id: number;
  name: string;
  /** Short unique display name; the full name while unknown. */
  label?: string;
  fullName?: string;
  firstName?: string | null;
  lastName?: string | null;
  nickname?: string | null;
  needsReview?: boolean;
}

export { personKey };

/** Second line of an option: full name and nickname, when they add information. */
export function personSecondLine(person: PersonOption): string {
  const label = person.label ?? person.name;
  const parts: string[] = [];
  if (label !== person.name) parts.push(person.name);
  if (person.nickname && person.nickname !== label && person.nickname !== person.name) {
    parts.push(`Spitzname ${person.nickname}`);
  }
  return parts.join(" · ");
}

export const isExactMatch = (person: PersonOption, search: string) =>
  isExactPersonMatch(person, search);

interface Props {
  people: readonly PersonOption[];
  label: string;
  placeholder: string;
  value: string;
  disabled?: boolean;
  describedBy?: string;
  initialFocus?: boolean;
  closeOnBlur?: boolean;
  maxOptions?: number;
  searchField?: boolean;
  onChange: (value: string) => void;
  onSelect: (person: PersonOption) => void;
  onConfirm?: () => void;
}

export default function PersonCombobox({
  people,
  label,
  placeholder,
  value,
  disabled,
  describedBy,
  initialFocus,
  closeOnBlur = true,
  maxOptions,
  searchField,
  onChange,
  onSelect,
  onConfirm,
}: Props) {
  const listId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [activePersonId, setActivePersonId] = useState<number | null>(null);
  const search = personKey(value);
  const matchingOptions = useMemo(() => {
    if (!search) return orderWithRecent(people, recentPersonIds());
    const matches = searchPersons(people, value);
    const exactIndex = matches.findIndex((person) => personKey(person.name) === search);
    const exact =
      exactIndex >= 0 ? exactIndex : matches.findIndex((person) => isExactMatch(person, search));
    return exact > 0
      ? [matches[exact], ...matches.slice(0, exact), ...matches.slice(exact + 1)]
      : matches;
  }, [people, search, value, open]);
  const options = maxOptions === undefined ? matchingOptions : matchingOptions.slice(0, maxOptions);

  const expanded = open && !disabled && options.length > 0;
  const activeIndex = options.findIndex((person) => person.id === activePersonId);
  const highlighted = expanded ? options[activeIndex] : undefined;
  const optionId = (index: number) => listId + "-" + index;

  useEffect(() => {
    if (expanded && activeIndex >= 0) {
      document.getElementById(listId + "-" + activeIndex)?.scrollIntoView({ block: "nearest" });
    }
  }, [activeIndex, expanded, listId]);

  const closeOptions = () => {
    setOpen(false);
    setActivePersonId(null);
  };

  const choosePerson = (person: PersonOption) => {
    onSelect(person);
    inputRef.current?.focus({ preventScroll: true });
    closeOptions();
  };

  return (
    <div
      className={searchField ? "cluster-person-combobox search-field" : "cluster-person-combobox"}
      onBlur={(event) => {
        if (closeOnBlur && !event.currentTarget.contains(event.relatedTarget)) closeOptions();
      }}
    >
      {searchField && <Icon name="search" size={18} />}
      <input
        ref={inputRef}
        type={searchField ? "search" : "text"}
        role="combobox"
        className="cluster-person-combobox__input"
        aria-label={label}
        aria-autocomplete="list"
        aria-expanded={expanded}
        aria-controls={expanded ? listId : undefined}
        aria-activedescendant={highlighted ? optionId(activeIndex) : undefined}
        aria-describedby={describedBy}
        placeholder={placeholder}
        data-initial-focus={initialFocus || undefined}
        value={value}
        disabled={disabled}
        onChange={(event) => {
          onChange(event.target.value);
          setActivePersonId(null);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onClick={() => setOpen(true)}
        onKeyDown={(event) => {
          if (event.nativeEvent.isComposing) return;
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            if (options.length === 0) return;
            event.preventDefault();
            const direction = event.key === "ArrowDown" ? 1 : -1;
            setOpen(true);
            const nextIndex =
              activeIndex < 0
                ? direction === 1
                  ? 0
                  : options.length - 1
                : (activeIndex + direction + options.length) % options.length;
            setActivePersonId(options[nextIndex].id);
          } else if (expanded && (event.key === "PageDown" || event.key === "PageUp")) {
            event.preventDefault();
            const nextIndex =
              event.key === "PageDown"
                ? Math.min(activeIndex + 8, options.length - 1)
                : Math.max(activeIndex - 8, 0);
            setActivePersonId(options[nextIndex].id);
          } else if (event.key === "Escape" && expanded) {
            event.preventDefault();
            closeOptions();
          } else if (event.key === "Enter") {
            event.preventDefault();
            // A held Enter must not fill in a name and then assign with the key repeat.
            if (event.repeat) return;
            if (highlighted) choosePerson(highlighted);
            else if (onConfirm) {
              closeOptions();
              onConfirm();
            } else {
              const exact = options.find((person) => isExactMatch(person, search));
              if (exact) choosePerson(exact);
            }
          }
        }}
      />
      {searchField && value && (
        <button
          type="button"
          className="search-field__clear"
          aria-label="Suche leeren"
          disabled={disabled}
          onClick={() => {
            onChange("");
            setActivePersonId(null);
            inputRef.current?.focus({ preventScroll: true });
          }}
        >
          <span aria-hidden="true">×</span>
        </button>
      )}
      {expanded && (
        <ul
          id={listId}
          className="cluster-person-combobox__menu"
          role="listbox"
          aria-label="Passende Personen"
          tabIndex={-1}
          onFocus={() => inputRef.current?.focus({ preventScroll: true })}
        >
          {options.map((person, index) => (
            <li
              id={optionId(index)}
              key={person.id}
              role="option"
              aria-selected={activeIndex === index}
              className="cluster-person-combobox__option"
              onMouseDown={(event) => event.preventDefault()}
              aria-label={
                personSecondLine(person)
                  ? `${person.label ?? person.name}, ${personSecondLine(person)}`
                  : undefined
              }
              onClick={() => choosePerson(person)}
            >
              <span className="cluster-person-combobox__label">{person.label ?? person.name}</span>
              {personSecondLine(person) && (
                <span className="cluster-person-combobox__detail" aria-hidden="true">
                  {personSecondLine(person)}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
