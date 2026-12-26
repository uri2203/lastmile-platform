import * as Notifications from 'expo-notifications';
import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';
import { post } from '../shared/api';
import { TOKEN_KEY } from '../shared/auth';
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

const PUSH_TOKEN_KEY = 'lastmile_push_token';
const PUSH_ENABLED_KEY = 'lastmile_push_enabled';
const handledResponses = new Set();

let pushEnabled = true;
let pushToken = null;
const pushListeners = new Set();

function emitPushState() {
  pushListeners.forEach((listener) => {
    try {
      listener();
    } catch (error) {
      console.error('push state listener error:', error);
    }
  });
}

export function subscribeToPushState(listener) {
  pushListeners.add(listener);
  return () => pushListeners.delete(listener);
}

export function getPushState() {
  return { enabled: pushEnabled, token: pushToken };
}

export async function loadPushState() {
  try {
    const [storedEnabled, storedToken] = await Promise.all([
      SecureStore.getItemAsync(PUSH_ENABLED_KEY),
      SecureStore.getItemAsync(PUSH_TOKEN_KEY),
    ]);
    pushEnabled = storedEnabled !== 'false';
    pushToken = storedToken || null;
  } catch (error) {
    console.error('Failed to load push notification settings:', error);
  }
  emitPushState();
  return getPushState();
}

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
    await Notifications.setNotificationChannelAsync('deliveries', {
      name: t('nav.deliveries'),
      importance: Notifications.AndroidImportance.HIGH,
      vibrationPattern: [0, 250, 250, 250],
      lightColor: '#6366f1',
    });
  }

  return true;
}

export async function registerForPushNotifications() {
  try {
    if (!pushEnabled) return null;

    const hasPermission = await requestNotificationPermissions();
    if (!hasPermission) return null;

    const tokenData = await Notifications.getExpoPushTokenAsync();
    const token = tokenData?.data;
    if (!token) return null;

    pushToken = token;
    await SecureStore.setItemAsync(PUSH_TOKEN_KEY, token);

    const storedToken = await SecureStore.getItemAsync(TOKEN_KEY);
    if (storedToken) {
      try {
        await post('/api/push/register', {
          push_token: token,
          platform: Platform.OS,
        });
      } catch (error) {
        console.error('Failed to register push token:', error);
      }
    }

    emitPushState();
    return token;
  } catch (error) {
    console.error('Error registering for push notifications:', error);
    return null;
  }
}

export async function enablePushNotifications() {
  pushEnabled = true;
  try {
    await SecureStore.setItemAsync(PUSH_ENABLED_KEY, 'true');
  } catch (error) {
    console.error('Failed to save push notification preference:', error);
  }
  emitPushState();
  return registerForPushNotifications();
}

export async function unregisterForPushNotifications() {
  pushEnabled = false;
  const tokenToRemove = pushToken || (await SecureStore.getItemAsync(PUSH_TOKEN_KEY));
  pushToken = null;
  try {
    await Promise.all([
      SecureStore.setItemAsync(PUSH_ENABLED_KEY, 'false'),
      SecureStore.deleteItemAsync(PUSH_TOKEN_KEY),
    ]);
  } catch (error) {
    console.error('Failed to clear push token:', error);
  }
  try {
    await clearAllNotifications();
  } catch (error) {
    console.error('Failed to clear notifications:', error);
  }
  try {
    const storedToken = await SecureStore.getItemAsync(TOKEN_KEY);
    if (storedToken && tokenToRemove) {
      await post('/api/push/unregister', { push_token: tokenToRemove, platform: Platform.OS });
    }
  } catch (error) {
    console.error('Failed to unregister push token:', error);
  }
  emitPushState();
  return true;
}

function getDeliveryIdFromData(data) {
  const raw = data?.ped_id ?? data?.cho_id ?? data?.deliveryId ?? data?.delivery_id;
  const deliveryId = Number(raw);
  return Number.isInteger(deliveryId) && deliveryId > 0 ? deliveryId : null;
}

function navigateToDelivery(navigation, deliveryId) {
  const target = navigation?.current || navigation;
  if (!target || typeof target.navigate !== 'function') return;

  const navigate = () => {
    try {
      target.navigate('Entregas', {
        screen: 'DeliveryDetail',
        params: { deliveryId },
      });
    } catch (error) {
      console.error('Failed to navigate from notification:', error);
    }
  };

  // Al abrir la app desde una notificación (background/kill), el navigator
  // puede no estar listo todavía: esperamos de forma acotada antes de navegar.
  if (typeof target.isReady === 'function' && !target.isReady()) {
    let attempts = 0;
    const timer = setInterval(() => {
      attempts += 1;
      if (target.isReady()) {
        clearInterval(timer);
        navigate();
      } else if (attempts >= 30) {
        clearInterval(timer);
      }
    }, 100);
    return;
  }

  navigate();
}

function handleNotificationResponse(response, navigation) {
  const identifier = response?.notification?.identifier;
  if (identifier && handledResponses.has(identifier)) return;
  if (identifier) {
    handledResponses.add(identifier);
    if (handledResponses.size > 50) {
      handledResponses.delete(handledResponses.values().next().value);
    }
  }

  const data = response?.notification?.request?.content?.data;
  const deliveryId = getDeliveryIdFromData(data);
  if (deliveryId != null) {
    navigateToDelivery(navigation, deliveryId);
  }
}

export function setupNotificationListeners(navigation) {
  notificationListener = Notifications.addNotificationReceivedListener((notification) => {
    console.log('Notification received:', notification);
  });

  responseListener = Notifications.addNotificationResponseReceivedListener((response) => {
    handleNotificationResponse(response, navigation);
  });

  // Responde también al toque que abrió la app desde segundo plano / frío.
  Notifications.getLastNotificationResponseAsync()
    .then((response) => {
      if (response) handleNotificationResponse(response, navigation);
    })
    .catch((error) => {
      console.error('Failed to read last notification response:', error);
    });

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
  loadPushState,
  getPushState,
  subscribeToPushState,
  registerForPushNotifications,
  enablePushNotifications,
  unregisterForPushNotifications,
  setupNotificationListeners,
  sendLocalNotification,
  clearAllNotifications,
};
