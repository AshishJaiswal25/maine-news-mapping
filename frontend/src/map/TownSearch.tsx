/**
 * The town search box on the News map.
 *
 * Typing lists matching towns; picking one hands it to the map, which zooms
 * there and opens the town as a click would. Arrow keys move through the
 * list, Enter picks, Escape closes it.
 */

import { useMemo, useRef, useState } from "react";

import { matchTowns, type TownOption } from "./townMatch";

interface Props {
  options: TownOption[];
  onPick: (option: TownOption) => void;
  onClear: () => void;
}

export function TownSearch({ options, onPick, onClear }: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const matches = useMemo(() => matchTowns(options, query), [options, query]);
  const showList = open && query.trim() !== "";

  const pick = (option: TownOption) => {
    setQuery(option.name);
    setOpen(false);
    inputRef.current?.blur();
    onPick(option);
  };

  const clear = () => {
    setQuery("");
    setOpen(false);
    onClear();
    inputRef.current?.focus();
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (matches.length === 0) return;
      setOpen(true);
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive((current) => (current + step + matches.length) % matches.length);
    } else if (event.key === "Enter") {
      const option = matches[active] ?? matches[0];
      if (option) pick(option);
    } else if (event.key === "Escape") {
      setOpen(false);
    }
  };

  return (
    <div className="town-search">
      <svg className="town-search-icon" viewBox="0 0 16 16" aria-hidden="true">
        <circle cx="7" cy="7" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.6" />
        <line x1="10.4" y1="10.4" x2="14" y2="14" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      </svg>
      <input
        ref={inputRef}
        type="text"
        role="combobox"
        aria-label="Search for a town"
        aria-expanded={showList}
        aria-controls="town-search-list"
        aria-activedescendant={showList && matches[active] ? `town-${matches[active].geoid}` : undefined}
        autoComplete="off"
        spellCheck={false}
        placeholder="Search a town"
        value={query}
        onChange={(event) => {
          setQuery(event.target.value);
          setActive(0);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={onKeyDown}
      />
      {query && (
        <button type="button" className="town-search-clear" aria-label="Clear search" onClick={clear}>
          ×
        </button>
      )}
      {showList && (
        <ul id="town-search-list" role="listbox" className="town-search-list">
          {matches.length === 0 ? (
            <li className="town-search-empty">No Maine town matches “{query.trim()}”</li>
          ) : (
            matches.map((option, index) => (
              <li
                key={option.geoid}
                id={`town-${option.geoid}`}
                role="option"
                aria-selected={index === active}
                className={index === active ? "active" : undefined}
                // Before the input's blur closes the list and drops the click.
                onMouseDown={(event) => event.preventDefault()}
                onMouseEnter={() => setActive(index)}
                onClick={() => pick(option)}
              >
                <span className="town-search-name">{option.name}</span>
                {option.county && <span className="town-search-county">{option.county} County</span>}
              </li>
            ))
          )}
        </ul>
      )}
    </div>
  );
}
