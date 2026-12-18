/**
 * Enclave search on the map's sub-bar, beside the routers': the instances on the map, found by
 * instance ID, the enclave's slug or a site's (or internet host's) name. Choosing one fits the map
 * to its markers and selects it.
 */
import React, { useState, useRef, useEffect, useMemo } from 'react';
import { useTopologyStore } from '../stores/topologyStore';
import { Feature } from '../types/slices';
import { MapEnclave, mapEnclaves, routersOf } from '../utils/mapLayer';

interface EnclaveDropdownProps {
  /** The instance and its markers on the map (those not hidden with their ISPs) */
  onEnclaveSelect: (instance: string, features: Feature[]) => void;
}

export const EnclaveDropdown: React.FC<EnclaveDropdownProps> = ({ onEnclaveSelect }) => {
  const [isOpen, setIsOpen] = useState(false);
  const [searchTerm, setSearchTerm] = useState('');
  const dropdownRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const { mapLayer, routers, hiddenISPs } = useTopologyStore();

  // Close dropdown when clicking outside
  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setIsOpen(false);
      }
    };

    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  // Focus input when dropdown opens
  useEffect(() => {
    if (isOpen && inputRef.current) {
      inputRef.current.focus();
    }
  }, [isOpen]);

  // The instances with a marker on the map: one whose routers' ISPs are all hidden isn't drawn
  const enclaves = useMemo(() => {
    const ispOf = new Map(routers.map((r) => [r.hostname, r.isp_name]));
    const drawn = (f: Feature) => !routersOf(f).every((r) => hiddenISPs.has(ispOf.get(r) ?? ''));
    return mapEnclaves(mapLayer).map((e) => ({ ...e, items: e.items.filter(drawn) })).filter((e) => e.items.length > 0);
  }, [mapLayer, routers, hiddenISPs]);

  const filtered = useMemo(() => {
    const term = searchTerm.trim().toLowerCase();
    if (!term) return enclaves;
    return enclaves.filter((e) =>
      e.instance.toLowerCase().includes(term) ||
      (e.slug ?? '').toLowerCase().includes(term) ||
      e.items.some((f) => (f.properties.name ?? '').toLowerCase().includes(term)));
  }, [enclaves, searchTerm]);

  const choose = (enclave: MapEnclave) => {
    onEnclaveSelect(enclave.instance, enclave.items);
    setIsOpen(false);
    setSearchTerm('');
  };

  return (
    <div className="header-dropdown" ref={dropdownRef}>
      <button
        className="dropdown-trigger"
        onClick={() => setIsOpen(!isOpen)}
      >
        {enclaves.length} {enclaves.length === 1 ? 'Enclave' : 'Enclaves'}
        <span className="dropdown-arrow">{isOpen ? '▲' : '▼'}</span>
      </button>

      {isOpen && (
        <div className="dropdown-menu router-dropdown-menu">
          <div className="dropdown-search">
            <input
              ref={inputRef}
              type="text"
              placeholder="Search enclaves..."
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
            />
          </div>
          <div className="dropdown-list">
            {filtered.length === 0 ? (
              <div className="dropdown-empty">No enclaves found</div>
            ) : (
              filtered.map((enclave) => (
                <button
                  key={enclave.instance}
                  className="dropdown-item router-item"
                  title={enclave.items.map((f) => f.properties.name).join(', ')}
                  onClick={() => choose(enclave)}
                >
                  <span className="isp-color-indicator enclave-indicator" />
                  <span className="dropdown-item-label">{enclave.instance}</span>
                  <span className="dropdown-item-detail">{enclave.slug ?? enclave.state}</span>
                </button>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
};
