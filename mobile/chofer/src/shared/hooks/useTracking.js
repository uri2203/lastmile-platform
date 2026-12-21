import { useState, useEffect, useCallback } from 'react';
import {
  getTrackingState,
  subscribeToTracking,
  startBackgroundLocation,
  stopBackgroundLocation,
} from '../../services/location';

export default function useTracking() {
  const [isTracking, setIsTracking] = useState(() => getTrackingState());

  useEffect(() => subscribeToTracking(() => setIsTracking(getTrackingState())), []);

  const startTracking = useCallback(() => startBackgroundLocation(), []);
  const stopTracking = useCallback(() => stopBackgroundLocation(), []);
  const toggleTracking = useCallback(
    () => (getTrackingState() ? stopTracking() : startTracking()),
    [startTracking, stopTracking]
  );

  return { isTracking, startTracking, stopTracking, toggleTracking };
}
