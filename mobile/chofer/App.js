import React, { useState, useEffect, useRef } from 'react';
import { Alert, StatusBar, View, Text, TouchableOpacity, StyleSheet } from 'react-native';
import { NavigationContainer } from '@react-navigation/native';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import * as TaskManager from 'expo-task-manager';

import ThemeContext from './src/theme-context';
import LoadingScreen from './src/components/LoadingScreen';
import LoginScreen from './src/screens/LoginScreen';
import MainNavigator from './src/navigation';
import useAuth from './src/hooks/useAuth';
import { post } from './src/shared/api';
import { initI18n, shouldNotifyRestart, useI18n } from './src/shared/i18n';
import { t } from './src/shared/i18n-core';
import { offlineQueue, startOfflineSync } from './src/services/offlineSync';
import LocationDisclosure from './src/components/LocationDisclosure';
import {
  startBackgroundLocation,
  stopBackgroundLocation,
  setDisclosureRequester,
  buildLocationPoint,
} from './src/services/location';
import {
  loadPushState,
  registerForPushNotifications,
  setupNotificationListeners,
} from './src/services/notifications';

const BACKGROUND_TASK_NAME = 'background-location-task';

TaskManager.defineTask(BACKGROUND_TASK_NAME, async ({ data, error }) => {
  if (error) {
    console.error('Background location task error:', error);
    return;
  }
  if (data?.locations?.length > 0) {
    // Se manda el lote completo (Android/iOS agrupan puntos con
    // deferredUpdatesInterval); antes solo se enviaba locations[0].
    const locations = data.locations.map(buildLocationPoint).filter(
      (p) => typeof p.latitude === 'number' && typeof p.longitude === 'number'
    );
    if (!locations.length) return;
    try {
      await post('/api/gps/update', { locations });
    } catch (err) {
      // Sin senal: los puntos se guardan y se mandan al volver la conexion.
      console.error('Failed to report background GPS:', err);
      try {
        await offlineQueue.enqueueGpsPoints(locations);
      } catch (queueError) {
        console.error('Failed to queue GPS points:', queueError);
      }
    }
  }
});

const Stack = createNativeStackNavigator();

class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }

  componentDidCatch(error, errorInfo) {
    console.error('App crashed:', error, errorInfo);
  }

  render() {
    if (this.state.hasError) {
      return (
        <View style={styles.errorContainer}>
          <Text style={styles.errorTitle}>{t('app.crashTitle')}</Text>
          <Text style={styles.errorMessage}>{String(this.state.error?.message || this.state.error)}</Text>
          <TouchableOpacity
            style={styles.errorButton}
            onPress={() => this.setState({ hasError: false, error: null })}
          >
            <Text style={styles.errorButtonText}>{t('common.retry')}</Text>
          </TouchableOpacity>
        </View>
      );
    }
    return this.props.children;
  }
}

const styles = StyleSheet.create({
  errorContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    backgroundColor: '#f9fafb',
    padding: 24,
  },
  errorTitle: {
    fontSize: 22,
    fontWeight: '700',
    color: '#111827',
    marginBottom: 8,
  },
  errorMessage: {
    fontSize: 14,
    color: '#6b7280',
    textAlign: 'center',
    marginBottom: 24,
  },
  errorButton: {
    backgroundColor: '#6366f1',
    paddingHorizontal: 32,
    paddingVertical: 12,
    borderRadius: 10,
  },
  errorButtonText: {
    color: '#ffffff',
    fontSize: 16,
    fontWeight: '600',
  },
});

function AppContent() {
  const { isLoading, isAuthenticated } = useAuth();
  // Idioma: el del telefono (o el elegido en Perfil); re-pinta la app al cambiarlo.
  useI18n();
  const [i18nReady, setI18nReady] = useState(false);
  const [isDarkMode, setIsDarkMode] = useState(false);
  const [showDisclosure, setShowDisclosure] = useState(false);
  const disclosureResolver = useRef(null);
  const navigationRef = useRef(null);

  // La divulgacion de ubicacion se muestra antes de pedir el permiso, tanto
  // al iniciar sesion como al activar el rastreo desde Perfil.
  useEffect(() => {
    setDisclosureRequester(
      () =>
        new Promise((resolve) => {
          disclosureResolver.current = resolve;
          setShowDisclosure(true);
        })
    );
    return () => setDisclosureRequester(null);
  }, []);

  const resolveDisclosure = (accepted) => {
    setShowDisclosure(false);
    const resolve = disclosureResolver.current;
    disclosureResolver.current = null;
    if (resolve) resolve(accepted);
  };

  useEffect(() => {
    initI18n()
      .then(async ({ language, needsRestart }) => {
        // Telefono en arabe: la direccion derecha-izquierda se aplica al reabrir.
        if (needsRestart && (await shouldNotifyRestart(language))) {
          Alert.alert(t('lang.restartTitle'), t('lang.restartBody'));
        }
      })
      .catch((err) => console.error('Failed to init i18n:', err))
      .finally(() => setI18nReady(true));
  }, []);

  useEffect(() => {
    loadPushState().catch((err) => console.error('Failed to load push state:', err));
    return setupNotificationListeners(navigationRef);
  }, []);

  useEffect(() => {
    if (isAuthenticated) {
      startBackgroundLocation().catch((err) =>
        console.error('Failed to start location:', err)
      );
      loadPushState()
        .then(() => registerForPushNotifications())
        .catch((err) => console.error('Failed to register push:', err));
      // Reintentos de lo guardado sin conexion (primer plano y cada 30 s).
      return startOfflineSync();
    } else {
      stopBackgroundLocation().catch((err) =>
        console.error('Failed to stop location:', err)
      );
    }
  }, [isAuthenticated]);

  const toggleTheme = () => setIsDarkMode((prev) => !prev);

  const theme = {
    dark: isDarkMode,
    colors: isDarkMode
      ? {
          background: '#111827',
          surface: '#1f2937',
          surfaceVariant: '#374151',
          primary: '#818cf8',
          primaryLight: '#312e81',
          onPrimary: '#111827',
          accent: '#fbbf24',
          text: '#f9fafb',
          textSecondary: '#9ca3af',
          textDisabled: '#4b5563',
          border: '#374151',
          error: '#ef4444',
          success: '#22c55e',
          warning: '#f59e0b',
          card: '#1f2937',
          cardBorder: '#374151',
        }
      : {
          background: '#f9fafb',
          surface: '#ffffff',
          surfaceVariant: '#f3f4f6',
          primary: '#6366f1',
          primaryLight: '#e0e7ff',
          onPrimary: '#ffffff',
          accent: '#f59e0b',
          text: '#111827',
          textSecondary: '#6b7280',
          textDisabled: '#d1d5db',
          border: '#e5e7eb',
          error: '#ef4444',
          success: '#22c55e',
          warning: '#f59e0b',
          card: '#ffffff',
          cardBorder: '#e5e7eb',
        },
  };

  if (isLoading || !i18nReady) {
    return <LoadingScreen message={t('app.starting')} />;
  }

  return (
    <ThemeContext.Provider value={{ theme: { ...theme.colors, dark: theme.dark }, toggleTheme, isDarkMode }}>
      <SafeAreaProvider>
        <NavigationContainer ref={navigationRef}>
          <StatusBar
            barStyle={isDarkMode ? 'light-content' : 'dark-content'}
            backgroundColor={isDarkMode ? '#111827' : '#ffffff'}
          />
          <Stack.Navigator screenOptions={{ headerShown: false }}>
            {isAuthenticated ? (
              <Stack.Screen name="Main" component={MainNavigator} />
            ) : (
              <Stack.Screen name="Login" component={LoginScreen} />
            )}
          </Stack.Navigator>
        </NavigationContainer>
        <LocationDisclosure
          visible={showDisclosure}
          onAccept={() => resolveDisclosure(true)}
          onDecline={() => resolveDisclosure(false)}
        />
      </SafeAreaProvider>
    </ThemeContext.Provider>
  );
}

export default function App() {
  return (
    <ErrorBoundary>
      <AppContent />
    </ErrorBoundary>
  );
}
