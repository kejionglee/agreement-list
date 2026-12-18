import { useState } from "react";
import { AddressAutocomplete } from "./AddressAutocomplete";
import { FormSection } from "./FormSection";
import { COLUMN_LABELS } from "../types";

interface PropertyFieldsProps {
  form: Record<string, string | number | null>;
  onChange: (key: string, value: string | null) => void;
  roomOptions: string[];
  onRoomOptionsChange: (options: string[]) => void;
}

export function PropertyFields({ form, onChange, roomOptions, onRoomOptionsChange }: PropertyFieldsProps) {
  const [query, setQuery] = useState("");
  const [mapsError, setMapsError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [editingRooms, setEditingRooms] = useState(false);
  const [newRoom, setNewRoom] = useState("");
  const hasMapsKey = Boolean(import.meta.env.VITE_GOOGLE_MAPS_API_KEY?.trim());
  const currentRoom = String(form.room_no ?? "").trim();
  const selectableRooms = currentRoom && !roomOptions.includes(currentRoom)
    ? [...roomOptions, currentRoom]
    : roomOptions;

  const addRoomOption = () => {
    const cleaned = newRoom.replace(/\s+/g, " ").trim();
    if (!cleaned) return;
    if (!roomOptions.some((item) => item.toLowerCase() === cleaned.toLowerCase())) {
      onRoomOptionsChange([...roomOptions, cleaned]);
    }
    onChange("room_no", cleaned);
    setNewRoom("");
  };

  const removeRoomOption = (option: string) => {
    onRoomOptionsChange(roomOptions.filter((item) => item !== option));
  };

  return (
    <FormSection id="form-property" title="Demised premises" description="The property covered by this agreement.">
      <div className="form-grid">
        {mapsError ? (
          <div className="property-maps-notice form-field-full">
            <p role="status">{mapsError}</p>
            {hasMapsKey && (
              <button type="button" className="btn btn-outline" onClick={() => {
                setAttempt((value) => value + 1);
                setMapsError(null);
              }}>Retry search</button>
            )}
          </div>
        ) : (
          <label className="form-field-full">
            <span className="field-label">Find an address with Google Maps</span>
            <AddressAutocomplete
              key={attempt}
              value={query}
              onChange={setQuery}
              onManualChange={(value) => {
                // A failed search must not replace an existing saved/manual address.
                if (!String(form.demised_premises ?? "").trim()) onChange("demised_premises", value || null);
              }}
              onLoadError={setMapsError}
              onStructuredChange={(fields) => {
                onChange("demised_block_building", null);
                onChange("demised_street", fields.street ?? null);
                onChange("demised_unit_level", fields.unitLevel ?? null);
                onChange("demised_city", fields.city ?? null);
                onChange("demised_state", fields.state ?? null);
                onChange("demised_postcode", fields.postcode ?? null);
                if (fields.full) onChange("demised_premises", fields.full);
                setQuery("");
              }}
              placeholder="Search a building, street or postcode"
            />
            <span className="property-help">Select a suggestion to fill the address, or enter it below.</span>
          </label>
        )}
        <label className="form-field-full">
          <span className="field-label">Full property address</span>
          <textarea
            value={form.demised_premises ?? ""}
            onChange={(event) => onChange("demised_premises", event.target.value || null)}
            placeholder="Unit or lot, building, street, postcode, city and state"
            rows={2}
            aria-describedby="property-address-help"
          />
          <span id="property-address-help" className="property-help">This address is saved as the demised premises.</span>
        </label>
        {(["demised_type", "demised_block_building", "demised_unit_level", "room_no", "carplate", "demised_street", "demised_city", "demised_state", "demised_postcode"] as const).map((key) => (
          key === "room_no" ? (
            <div key={key} className="room-field-wrap">
              <div className="room-label-row">
                <label htmlFor="agreement-room-no" className="field-label">{COLUMN_LABELS[key]}</label>
                <button
                  type="button"
                  className="room-customize-btn"
                  aria-expanded={editingRooms}
                  onClick={() => setEditingRooms((open) => !open)}
                >
                  {editingRooms ? "Done" : "Customize"}
                </button>
              </div>
              <select
                id="agreement-room-no"
                value={form[key] ?? ""}
                onChange={(event) => onChange(key, event.target.value || null)}
              >
                <option value="">Select...</option>
                {selectableRooms.map((room) => <option key={room} value={room}>{room}</option>)}
              </select>
              {editingRooms && (
                <div className="room-options-editor">
                  <div className="room-options-add">
                    <input
                      type="text"
                      value={newRoom}
                      maxLength={100}
                      placeholder="Add room option (e.g. Room 1, PIII-3A)"
                      onChange={(event) => setNewRoom(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") {
                          event.preventDefault();
                          addRoomOption();
                        }
                      }}
                    />
                    <button type="button" className="btn btn-outline btn-sm" onClick={addRoomOption} disabled={!newRoom.trim()}>
                      Add
                    </button>
                  </div>
                  {roomOptions.length > 0 ? (
                    <div className="room-option-chips">
                      {roomOptions.map((option) => (
                        <span key={option} className="room-option-chip">
                          <span>{option}</span>
                          <button
                            type="button"
                            aria-label={`Remove ${option}`}
                            onClick={() => removeRoomOption(option)}
                          >
                            ×
                          </button>
                        </span>
                      ))}
                    </div>
                  ) : (
                    <span className="property-help">No room options yet. Add one above.</span>
                  )}
                </div>
              )}
            </div>
          ) : (
            <label key={key} className={key === "demised_street" ? "form-field-full" : undefined}>
              <span className="field-label">{COLUMN_LABELS[key]}</span>
              {key === "demised_type" ? (
                <select value={form[key] ?? ""} onChange={(event) => onChange(key, event.target.value || null)}>
                  <option value="">Select...</option>
                  {["Shop", "Office", "Shared Office", "Room", "Unit", "Land", "Warehouse", "Other"].map((type) => <option key={type}>{type}</option>)}
                </select>
              ) : (
                <input type="text" value={form[key] ?? ""} onChange={(event) => onChange(key, event.target.value || null)} />
              )}
            </label>
          )
        ))}
      </div>
    </FormSection>
  );
}
