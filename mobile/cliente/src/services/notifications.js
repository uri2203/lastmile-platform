import * as Notifications from 'expo-notifications';
import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';
import { post } from '../shared/api';
import { TOKEN_KEY, PUSH_TOKEN_KEY, NOTIFICATIONS_ENABLED_KEY } from '../shared/auth';
import { t } from '../shared/i18n-core';

Notifications.setNotificationHandler({
  handleNotification: async () => ({
    shouldShowAlert: true,
    shouldPlaySound: true,
    shouldSetBadge: true,
  }),
});

let notificationListener = null;
let responseListener = null;

export async function requestNotificationPermissions() {
  const { status: existingStatus } = await Notifications.getPermissionsAsync();
  let finalStatus = existingStatus;

  if (existingStatus !== 'granted') {
    const { status } = await Notifications.requestPermissionsAsync();
    finalStatus = status;
  }

  if (finalStatus !== 'granted') {
    return false;
  }

  if (Platform.OS === 'android') {
    await Notifications.setNotificationChannelAsync('shipments', {
      name: t('nav.shipments'),
      importance: Notifications.AndroidImportance.HIGH,
      vibrationPattern: [0, 250, 250, 250],
      lightColor: '#6366f1',
    });

    await Notifications.setNotificationChannelAsync('invoices', {
      name: t('invoices.title'),
      importance: Notifications.AndroidImportance.DEFAULT,
      lightColor: '#6366f1',
    });
  }

  return true;
}

export async function getStoredPushToken() {
  return SecureStore.getItemAsync(PUSH_TOKEN_KEY);
}

export async function isPushNotificationsEnabled() {
  const flag = await SecureStore.getItemAsync(NOTIFICATIONS_ENABLED_KEY);
  return flag !== 'false';
}

export async function registerForPushNotifications() {
  try {
    const hasPermission = await requestNotificationPermissions();
    if (!hasPermission) return null;

    const tokenData = await Notifications.getExpoPushTokenAsync();
    const pushToken = tokenData.data;
    await SecureStore.setItemAsync(PUSH_TOKEN_KEY, pushToken);

    const storedToken = await SecureStore.getItemAsync(TOKEN_KEY);
    if (storedToken) {
      await post('/api/push/register', {
        push_token: pushToken,
        platform: Platform.OS,
        role: 'cliente',
      });
    }

    await SecureStore.setItemAsync(NOTIFICATIONS_ENABLED_KEY, 'true');
    return pushToken;
  } catch (error) {
    console.error('Error registering for push notifications:', error);
    return null;
  }
}

export async function unregisterForPushNotifications() {
  const pushToken = await getStoredPushToken();
  if (pushToken) {
    await post('/api/push/unregister', {
      push_token: pushToken,
      platform: Platform.OS,
      role: 'cliente',
    });
    await SecureStore.deleteItemAsync(PUSH_TOKEN_KEY);
  }
  await SecureStore.setItemAsync(NOTIFICATIONS_ENABLED_KEY, 'false');
}

function firstValue(data, keys) {
  for (const key of keys) {
    const value = data[key];
    if (value !== undefined && value !== null && value !== '') return value;
  }
  return null;
}

export function getNotificationTarget(data) {
  if (!data) return null;

  const type = String(data.type || data.tipo || '').toLowerCase();
  const pedId = firstValue(data, ['ped_id', 'pedido_id', 'shipment_id', 'shipmentId']);
  const invoiceId = firstValue(data, ['invoice_id', 'factura_id', 'invoiceId', 'fac_id']);
  const isInvoice =
    /factur|invoice|cfdi|pago|payment/.test(type) || (invoiceId !== null && pedId === null);

  if (isInvoice) {
    return {
      tab: 'Envíos',
      screen: 'Invoices',
      params: invoiceId !== null ? { invoiceId: String(invoiceId) } : {},
    };
  }

  if (pedId !== null) {
    return {
      tab: 'Rastrear',
      screen: 'ShipmentDetail',
      params: { shipmentId: String(pedId) },
    };
  }

  if (/pedido|shipment|envio|entrega|chofer/.test(type) || data.cho_id != null) {
    return { tab: 'Rastrear', screen: 'TrackingList', params: {} };
  }

  return null;
}

function navigateToTarget(target, navigation) {
  if (!target || !navigation) return;

  const go = () => navigation.navigate(target.tab, { screen: target.screen, params: target.params });

  if (typeof navigation.isReady === 'function' && !navigation.isReady()) {
    if (typeof navigation.addListener === 'function') {
      const unsubscribe = navigation.addListener('ready', () => {
        if (typeof unsubscribe === 'function') unsubscribe();
        go();
      });
      return;
    }
    setTimeout(go, 500);
    return;
  }

  go();
}

export function handleNotificationResponse(response, navigation) {
  const data = response?.notification?.request?.content?.data;
  navigateToTarget(getNotificationTarget(data), navigation);
}

export function setupNotificationListeners(navigation) {
  notificationListener = Notifications.addNotificationReceivedListener((notification) => {
    console.log('Notification received:', notification?.request?.content?.data);
  });

  responseListener = Notifications.addNotificationResponseReceivedListener((response) => {
    handleNotificationResponse(response, navigation);
  });

  if (typeof Notifications.getLastNotificationResponseAsync === 'function') {
    Notifications.getLastNotificationResponseAsync()
      .then((response) => {
        if (response) handleNotificationResponse(response, navigation);
      })
      .catch((error) => console.error('Error reading last notification response:', error));
  }

  return () => {
    if (notificationListener) {
      Notifications.removeNotificationSubscription(notificationListener);
      notificationListener = null;
    }
    if (responseListener) {
      Notifications.removeNotificationSubscription(responseListener);
      responseListener = null;
    }
  };
}

export async function sendLocalNotification(title, body, data = {}) {
  await Notifications.scheduleNotificationAsync({
    content: {
      title,
      body,
      data,
      sound: true,
      priority: Notifications.AndroidNotificationPriority.HIGH,
    },
    trigger: null,
  });
}

export async function clearAllNotifications() {
  await Notifications.dismissAllNotificationsAsync();
  await Notifications.cancelAllScheduledNotificationsAsync();
}

export default {
  requestNotificationPermissions,
  getStoredPushToken,
  isPushNotificationsEnabled,
  registerForPushNotifications,
  unregisterForPushNotifications,
  getNotificationTarget,
  handleNotificationResponse,
  setupNotificationListeners,
  sendLocalNotification,
  clearAllNotifications,
};
