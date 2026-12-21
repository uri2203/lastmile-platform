import { useState, useEffect, useCallback } from 'react';
import {
  getPushState,
  subscribeToPushState,
  loadPushState,
  registerForPushNotifications,
  enablePushNotifications,
  unregisterForPushNotifications,
} from '../../services/notifications';

export default function usePushNotifications() {
  const [state, setState] = useState(() => getPushState());

  useEffect(() => {
    loadPushState().catch((error) =>
      console.error('Failed to load push notification settings:', error)
    );
    return subscribeToPushState(() => setState(getPushState()));
  }, []);

  const enable = useCallback(() => enablePushNotifications(), []);
  const disable = useCallback(() => unregisterForPushNotifications(), []);
  const toggle = useCallback(
    () => (getPushState().enabled ? disable() : enable()),
    [enable, disable]
  );

  return { enabled: state.enabled, token: state.token, enable, disable, toggle };
}
