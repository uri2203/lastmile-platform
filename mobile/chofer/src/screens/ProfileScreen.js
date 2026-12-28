import React, { useState, useEffect } from 'react';
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  Switch,
  Alert,
  Linking,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useTheme } from '../theme-context';
import Card from '../shared/components/Card';
import Avatar from '../shared/components/Avatar';
import Button from '../shared/components/Button';
import { get } from '../shared/api';
import { colors, typography, spacing, borderRadius, shadows } from '../shared/theme';
import useAuth from '../hooks/useAuth';
import useTracking from '../shared/hooks/useTracking';
import usePushNotifications from '../shared/hooks/usePushNotifications';
import { SUPPORT_EMAIL, API_URL } from '../shared/config';
import DeleteAccountModal from '../components/DeleteAccountModal';
import LanguagePicker from '../components/LanguagePicker';
import { useI18n, directionalIcon } from '../shared/i18n';
import { offlineQueue } from '../services/offlineSync';

const APP_VERSION = '2.0.0';

export default function ProfileScreen() {
  const { user, logout } = useAuth();
  const { theme, toggleTheme, isDarkMode } = useTheme();
  const { t } = useI18n();
  const insets = useSafeAreaInsets();

  const [stats, setStats] = useState({
    today: 0,
    week: 0,
    month: 0,
    rating: null,
  });
  const [showDelete, setShowDelete] = useState(false);
  const { isTracking: gpsEnabled, toggleTracking } = useTracking();
  const { enabled: notificationsEnabled, toggle: toggleNotifications } = usePushNotifications();

  useEffect(() => {
    fetchStats();
  }, []);

  const fetchStats = async () => {
    try {
      const data = await get('/api/chofer/stats');
      setStats({
        today: data?.today || 0,
        week: data?.week || 0,
        month: data?.month || 0,
        // null = aun sin calificaciones de clientes (no se inventa un valor)
        rating: typeof data?.rating === 'number' ? data.rating : null,
      });
    } catch (error) {
      console.error('Error fetching stats:', error);
    }
  };

  const handleLogout = async () => {
    // Si hay entregas guardadas sin conexion, se avisa: al cerrar sesion se pierden.
    const pending = await offlineQueue.size().catch(() => 0);
    const message = pending > 0
      ? t('profile.logoutPending', { count: pending })
      : t('profile.logoutConfirm');
    Alert.alert(t('profile.logout'), message, [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('profile.logout'),
        style: 'destructive',
        onPress: async () => {
          await offlineQueue.clear().catch(() => {});
          logout();
        },
      },
    ]);
  };

  const handleMenuPress = (item) => {
    if (item.key === 'support') {
      Alert.alert(t('profile.support'), t('profile.supportBody', { email: SUPPORT_EMAIL }));
      return;
    }
    if (item.key === 'privacy') {
      Linking.openURL(`${API_URL}/legal/aviso-privacidad.html`);
      return;
    }
    if (item.key === 'delete') {
      setShowDelete(true);
      return;
    }
    if (item.key === 'about') {
      Alert.alert(t('profile.about'), t('profile.aboutBody', { version: APP_VERSION, email: SUPPORT_EMAIL }));
      return;
    }
    Alert.alert(item.label, t('profile.comingSoon'));
  };

  const menuItems = [
    { icon: 'document-text-outline', label: t('profile.documents'), key: 'documents' },
    { icon: 'wallet-outline', label: t('profile.payments'), key: 'payments' },
    { icon: 'chatbubble-ellipses-outline', label: t('profile.support'), key: 'support' },
    { icon: 'information-circle-outline', label: t('profile.about'), key: 'about' },
    { icon: 'shield-checkmark-outline', label: t('common.privacy'), key: 'privacy' },
    { icon: 'trash-outline', label: t('deleteAccount.title'), key: 'delete' },
  ];

  return (
    <View style={[styles.container, { backgroundColor: theme.background, paddingTop: insets.top }]}>
      <View style={[styles.header, { backgroundColor: theme.surface, borderBottomColor: theme.border }]}>
        <Text style={[styles.headerTitle, { color: theme.text }]}>{t('profile.title')}</Text>
      </View>

      <ScrollView contentContainerStyle={styles.scrollContent} showsVerticalScrollIndicator={false}>
        <View style={styles.profileSection}>
          <View style={styles.avatarContainer}>
            <Avatar name={user?.nombre || t('login.driverSubtitle')} size="lg" online={gpsEnabled} />
            <TouchableOpacity style={[styles.cameraBtn, { backgroundColor: theme.primary }]}>
              <Ionicons name="camera" size={16} color="#ffffff" />
            </TouchableOpacity>
          </View>
          <Text style={[styles.userName, { color: theme.text }]}>{user?.nombre || t('login.driverSubtitle')}</Text>
          {user?.email && (
            <Text style={[styles.userEmail, { color: theme.textSecondary }]}>{user.email}</Text>
          )}
          {user?.telefono && (
            <Text style={[styles.userPhone, { color: theme.textSecondary }]}>{user.telefono}</Text>
          )}
        </View>

        <View style={[styles.statsGrid, { backgroundColor: theme.surface, borderColor: theme.cardBorder }]}>
          <ProfileStat icon="cube-outline" label={t('history.filter.today')} value={stats.today} color={theme.primary} theme={theme} />
          <ProfileStat icon="calendar-outline" label={t('history.filter.week')} value={stats.week} color={colors.accent[500]} theme={theme} />
          <ProfileStat icon="bar-chart-outline" label={t('history.filter.month')} value={stats.month} color={colors.success[500]} theme={theme} />
          <ProfileStat icon="star-outline" label={t('profile.rating')} value={stats.rating === null ? '—' : Number(stats.rating).toFixed(1)} color={colors.accent[400]} theme={theme} />
        </View>

        <Card style={[styles.settingsCard, { backgroundColor: theme.card, borderColor: theme.cardBorder }]}>
          <Text style={[styles.sectionTitle, { color: theme.text }]}>{t('profile.settings')}</Text>

          <View style={[styles.settingRow, { borderBottomColor: theme.border }]}>
            <View style={styles.settingLeft}>
              <Ionicons name="navigate" size={20} color={theme.primary} />
              <Text style={[styles.settingLabel, { color: theme.text }]}>{t('profile.gps')}</Text>
            </View>
            <Switch
              value={gpsEnabled}
              onValueChange={toggleTracking}
              trackColor={{ false: theme.border, true: theme.primary + '60' }}
              thumbColor={gpsEnabled ? theme.primary : theme.textDisabled}
            />
          </View>

          <View style={[styles.settingRow, { borderBottomColor: theme.border }]}>
            <View style={styles.settingLeft}>
              <Ionicons name="notifications" size={20} color={colors.accent[500]} />
              <Text style={[styles.settingLabel, { color: theme.text }]}>{t('profile.notifications')}</Text>
            </View>
            <Switch
              value={notificationsEnabled}
              onValueChange={toggleNotifications}
              trackColor={{ false: theme.border, true: colors.accent[500] + '60' }}
              thumbColor={notificationsEnabled ? colors.accent[500] : theme.textDisabled}
            />
          </View>

          <View style={[styles.settingRow, { borderBottomColor: theme.border }]}>
            <View style={styles.settingLeft}>
              <Ionicons name="moon" size={20} color={colors.primary[400]} />
              <Text style={[styles.settingLabel, { color: theme.text }]}>{t('profile.darkMode')}</Text>
            </View>
            <Switch
              value={isDarkMode}
              onValueChange={toggleTheme}
              trackColor={{ false: theme.border, true: colors.primary[400] + '60' }}
              thumbColor={isDarkMode ? colors.primary[400] : theme.textDisabled}
            />
          </View>

          <LanguagePicker theme={theme} />
        </Card>

        <Card style={[styles.menuCard, { backgroundColor: theme.card, borderColor: theme.cardBorder }]}>
          {menuItems.map((item, index) => (
            <TouchableOpacity
              key={item.key}
              style={[
                styles.menuRow,
                index < menuItems.length - 1 && { borderBottomColor: theme.border, borderBottomWidth: 1 },
              ]}
              onPress={() => handleMenuPress(item)}
            >
              <View style={styles.menuLeft}>
                <Ionicons name={item.icon} size={22} color={theme.textSecondary} />
                <Text style={[styles.menuLabel, { color: theme.text }]}>{item.label}</Text>
              </View>
              <Ionicons name={directionalIcon('chevron-forward')} size={18} color={theme.textDisabled} />
            </TouchableOpacity>
          ))}
        </Card>

        <Button
          title={t('profile.logout')}
          onPress={handleLogout}
          variant="danger"
          size="lg"
          icon={<Ionicons name="log-out-outline" size={20} color="#ffffff" />}
          style={styles.logoutBtn}
        />

        <Text style={[styles.versionText, { color: theme.textDisabled }]}>
          {t('profile.version', { version: APP_VERSION })}
        </Text>
      </ScrollView>
      <DeleteAccountModal
        visible={showDelete}
        theme={theme}
        onClose={() => setShowDelete(false)}
        onDeleted={() => {
          setShowDelete(false);
          logout();
        }}
      />
    </View>
  );
}

function ProfileStat({ icon, label, value, color, theme }) {
  return (
    <View style={styles.profileStatItem}>
      <View style={[styles.profileStatIcon, { backgroundColor: color + '15' }]}>
        <Ionicons name={icon} size={20} color={color} />
      </View>
      <Text style={[styles.profileStatValue, { color: theme.text }]}>{value}</Text>
      <Text style={[styles.profileStatLabel, { color: theme.textSecondary }]}>{label}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: spacing[4],
    paddingVertical: spacing[3],
    borderBottomWidth: 1,
  },
  headerTitle: { fontSize: typography.fontSize.xl, fontWeight: '700' },
  scrollContent: { paddingBottom: 40 },
  profileSection: { alignItems: 'center', paddingVertical: spacing[8] },
  avatarContainer: { position: 'relative', marginBottom: spacing[4] },
  cameraBtn: {
    position: 'absolute',
    bottom: 0,
    right: -4,
    width: 32,
    height: 32,
    borderRadius: 16,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 2,
    borderColor: '#ffffff',
  },
  userName: { fontSize: typography.fontSize['2xl'], fontWeight: '700', marginBottom: spacing[1] },
  userEmail: { fontSize: typography.fontSize.base, marginBottom: 2 },
  userPhone: { fontSize: typography.fontSize.sm },
  statsGrid: {
    flexDirection: 'row',
    marginHorizontal: spacing[4],
    marginBottom: spacing[4],
    borderRadius: borderRadius.lg,
    paddingVertical: spacing[4],
    borderWidth: 1,
    ...shadows.sm,
  },
  profileStatItem: { flex: 1, alignItems: 'center' },
  profileStatIcon: { width: 40, height: 40, borderRadius: 20, alignItems: 'center', justifyContent: 'center', marginBottom: spacing[2] },
  profileStatValue: { fontSize: typography.fontSize.lg, fontWeight: '700' },
  profileStatLabel: { fontSize: typography.fontSize.xs, marginTop: 2 },
  settingsCard: { marginHorizontal: spacing[4], marginBottom: spacing[4] },
  sectionTitle: { fontSize: typography.fontSize.lg, fontWeight: '700', marginBottom: spacing[4] },
  settingRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingVertical: spacing[3],
    borderBottomWidth: 1,
  },
  settingLeft: { flexDirection: 'row', alignItems: 'center' },
  settingLabel: { fontSize: typography.fontSize.base, fontWeight: '500', marginLeft: spacing[3] },
  menuCard: { marginHorizontal: spacing[4], marginBottom: spacing[4] },
  menuRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingVertical: spacing[4],
  },
  menuLeft: { flexDirection: 'row', alignItems: 'center' },
  menuLabel: { fontSize: typography.fontSize.base, fontWeight: '500', marginLeft: spacing[3] },
  logoutBtn: { marginHorizontal: spacing[4], marginBottom: spacing[4] },
  versionText: { textAlign: 'center', fontSize: typography.fontSize.xs },
});
