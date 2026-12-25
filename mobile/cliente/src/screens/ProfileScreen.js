import React, { useState, useEffect } from 'react';
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  Switch,
  Alert,
  Modal,
  ActivityIndicator,
  Linking,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useTheme } from '../theme-context';
import useAuth from '../hooks/useAuth';
import Card from '../shared/components/Card';
import Avatar from '../shared/components/Avatar';
import { get } from '../shared/api';
import { formatCurrency } from '../shared/formatters';
import { SUPPORT_EMAIL, API_BASE_URL } from '../shared/constants';
import DeleteAccountModal from '../components/DeleteAccountModal';
import LanguagePicker from '../components/LanguagePicker';
import { useI18n, directionalIcon } from '../shared/i18n';
import { localizedError } from '../shared/errors';
import { colors, typography, spacing, borderRadius, shadows } from '../shared/theme';
import {
  isPushNotificationsEnabled,
  registerForPushNotifications,
  unregisterForPushNotifications,
} from '../services/notifications';

const SECTION_ENDPOINTS = {
  payments: '/api/mobile/payment-methods',
  tax: '/api/mobile/fiscal-profile',
};

const APP_VERSION = '2.0.0';

export default function ProfileScreen({ navigation }) {
  const { theme, toggleTheme, isDarkMode } = useTheme();
  const { t } = useI18n();
  const { user, logout } = useAuth();
  const [stats, setStats] = useState({ totalShipments: 0, totalSpent: 0 });
  const [notificationsEnabled, setNotificationsEnabled] = useState(true);
  const [notificationsLoading, setNotificationsLoading] = useState(false);
  const [activeSection, setActiveSection] = useState(null);
  const [sectionLoading, setSectionLoading] = useState(false);
  const [sectionData, setSectionData] = useState(null);
  const [sectionError, setSectionError] = useState(null);
  const [showDelete, setShowDelete] = useState(false);

  useEffect(() => {
    fetchStats();
    isPushNotificationsEnabled()
      .then(setNotificationsEnabled)
      .catch(() => setNotificationsEnabled(false));
  }, []);

  const fetchStats = async () => {
    try {
      const data = await get('/api/shipments/stats');
      setStats({
        totalShipments: data?.total || data?.totalShipments || 0,
        totalSpent: data?.totalSpent || data?.totalSpent || 0,
      });
    } catch (error) {
      console.error('Stats fetch error:', error);
    }
  };

  const handleNotificationToggle = async (value) => {
    setNotificationsLoading(true);
    try {
      if (value) {
        const token = await registerForPushNotifications();
        if (!token) {
          Alert.alert(t('profile.notifications'), t('profile.notificationsDenied'));
          return;
        }
      } else {
        await unregisterForPushNotifications();
      }
      setNotificationsEnabled(value);
    } catch (error) {
      Alert.alert(t('common.error'), localizedError(error, 'profile.notificationsError'));
    } finally {
      setNotificationsLoading(false);
    }
  };

  const openSection = async (id) => {
    setActiveSection(id);
    setSectionLoading(true);
    setSectionError(null);
    setSectionData(null);
    try {
      const data = await get(SECTION_ENDPOINTS[id]);
      setSectionData(data);
    } catch (error) {
      setSectionError(localizedError(error, 'profile.sectionError'));
    } finally {
      setSectionLoading(false);
    }
  };

  const renderSectionContent = () => {
    if (activeSection === 'payments') {
      const methods = Array.isArray(sectionData)
        ? sectionData
        : sectionData?.payment_methods || sectionData?.methods || sectionData?.data || [];
      if (methods.length === 0) {
        return (
          <Text style={[styles.sectionEmpty, { color: theme.textSecondary }]}>{t('profile.noPaymentMethods')}</Text>
        );
      }
      return methods.map((method, index) => {
        const code = String(method.code || method.id || '').toUpperCase();
        const codeKey = code === 'EFECTIVO' ? 'payment.cashOnDelivery' : `payment.${code}`;
        const brand = (code && t(codeKey) !== codeKey ? t(codeKey) : null)
          || method.brand || method.type || method.metodo || t('profile.paymentMethod');
        const last4 = method.last4 || method.last_four || method.masked_number || '';
        const label = last4 ? `${brand} ···· ${String(last4).slice(-4)}` : brand;
        return (
          <View
            key={method.id || method.token || String(index)}
            style={[styles.sectionItem, { borderBottomColor: theme.border }]}
          >
            <Ionicons name="card-outline" size={20} color={theme.primary} />
            <View style={styles.sectionItemBody}>
              <Text style={[styles.sectionItemTitle, { color: theme.text }]}>{label}</Text>
              {method.expiry ? (
                <Text style={[styles.sectionItemSubtitle, { color: theme.textSecondary }]}>
                  {t('profile.expires', { date: method.expiry })}
                </Text>
              ) : null}
            </View>
            {method.is_default || method.default ? (
              <Ionicons name="checkmark-circle" size={18} color={colors.success[500]} />
            ) : null}
          </View>
        );
      });
    }

    const profile =
      sectionData?.fiscal_profile || sectionData?.profile || sectionData?.data || sectionData || {};
    const rows = [
      { label: t('profile.legalName'), value: profile.razon_social || profile.nombre || profile.name },
      { label: t('profile.rfc'), value: profile.rfc },
      { label: t('profile.email'), value: profile.email || profile.correo },
      { label: t('detail.phone'), value: profile.phone || profile.telefono },
      { label: t('detail.address'), value: profile.address || profile.direccion },
    ].filter((row) => row.value);
    if (rows.length === 0) {
      return (
        <Text style={[styles.sectionEmpty, { color: theme.textSecondary }]}>{t('profile.noTaxData')}</Text>
      );
    }
    return rows.map((row) => (
      <View key={row.label} style={[styles.sectionItem, { borderBottomColor: theme.border }]}>
        <View style={styles.sectionItemBody}>
          <Text style={[styles.sectionLabel, { color: theme.textSecondary }]}>{row.label}</Text>
          <Text style={[styles.sectionItemTitle, { color: theme.text }]}>{String(row.value)}</Text>
        </View>
      </View>
    ));
  };

  const handleLogout = () => {
    Alert.alert(t('profile.logout'), t('profile.logoutConfirm'), [
      { text: t('common.cancel'), style: 'cancel' },
      { text: t('profile.logout'), style: 'destructive', onPress: logout },
    ]);
  };

  const menuItems = [
    {
      id: 'tax',
      label: t('profile.taxData'),
      icon: 'document-text',
      color: colors.primary[500],
    },
    {
      id: 'addresses',
      label: t('profile.addresses'),
      icon: 'location',
      color: colors.success[500],
    },
    {
      id: 'payments',
      label: t('profile.paymentMethods'),
      icon: 'card',
      color: '#7c3aed',
    },
    {
      id: 'support',
      label: t('profile.support'),
      icon: 'help-circle',
      color: colors.error[500],
    },
    {
      id: 'about',
      label: t('profile.about'),
      icon: 'information-circle',
      color: colors.neutral[500],
    },
    {
      id: 'privacy',
      label: t('common.privacy'),
      icon: 'shield-checkmark',
      color: colors.primary[500],
    },
    {
      id: 'delete',
      label: t('deleteAccount.title'),
      icon: 'trash',
      color: colors.error[500],
    },
  ];

  const handleMenuPress = (id) => {
    if (id === 'payments' || id === 'tax') {
      openSection(id);
      return;
    }
    switch (id) {
      case 'support':
        Alert.alert(t('profile.support'), t('profile.supportBody', { email: SUPPORT_EMAIL }));
        break;
      case 'privacy':
        Linking.openURL(`${API_BASE_URL}/legal/aviso-privacidad.html`);
        break;
      case 'delete':
        setShowDelete(true);
        break;
      case 'about':
        Alert.alert('Last Mile', t('profile.aboutClientBody', { version: APP_VERSION }));
        break;
      default:
        Alert.alert(t('profile.comingSoonTitle'), t('profile.comingSoon'));
    }
  };

  return (
    <ScrollView
      style={[styles.container, { backgroundColor: theme.background }]}
      contentContainerStyle={styles.contentContainer}
      showsVerticalScrollIndicator={false}
    >
      {/* Profile Header */}
      <View style={[styles.profileHeader, { backgroundColor: theme.primary }]}>
        <Avatar name={user?.nombre || t('common.client')} size="lg" />
        <Text style={styles.profileName}>{user?.nombre || t('common.client')}</Text>
        {user?.empresa && (
          <Text style={styles.profileCompany}>{user.empresa}</Text>
        )}
      </View>

      {/* Account Info */}
      <Card style={[styles.infoCard, { backgroundColor: theme.surface, marginTop: -20 }]}>
        <View style={styles.infoRow}>
          <Ionicons name="mail-outline" size={18} color={theme.textSecondary} />
          <Text style={[styles.infoLabel, { color: theme.textSecondary }]}>{t('profile.email')}</Text>
          <Text style={[styles.infoValue, { color: theme.text }]}>
            {user?.email || '—'}
          </Text>
        </View>
        <View style={styles.infoRow}>
          <Ionicons name="call-outline" size={18} color={theme.textSecondary} />
          <Text style={[styles.infoLabel, { color: theme.textSecondary }]}>{t('detail.phone')}</Text>
          <Text style={[styles.infoValue, { color: theme.text }]}>
            {user?.phone || user?.telefono || '—'}
          </Text>
        </View>
        <View style={styles.infoRow}>
          <Ionicons name="card-outline" size={18} color={theme.textSecondary} />
          <Text style={[styles.infoLabel, { color: theme.textSecondary }]}>{t('profile.rfc')}</Text>
          <Text style={[styles.infoValue, { color: theme.text }]}>
            {user?.rfc || '—'}
          </Text>
        </View>
      </Card>

      {/* Stats */}
      <View style={styles.statsRow}>
        <Card style={[styles.statCard, { backgroundColor: theme.surface }]}>
          <Text style={[styles.statNumber, { color: theme.primary }]}>
            {stats.totalShipments}
          </Text>
          <Text style={[styles.statLabel, { color: theme.textSecondary }]}>{t('profile.totalShipments')}</Text>
        </Card>
        <Card style={[styles.statCard, { backgroundColor: theme.surface }]}>
          <Text style={[styles.statNumber, { color: colors.success[500] }]}>
            {formatCurrency(stats.totalSpent)}
          </Text>
          <Text style={[styles.statLabel, { color: theme.textSecondary }]}>{t('profile.totalSpent')}</Text>
        </Card>
      </View>

      {/* Dark Mode Toggle */}
      <Card style={[styles.settingCard, { backgroundColor: theme.surface }]}>
        <View style={styles.settingRow}>
          <View style={styles.settingLeft}>
            <Ionicons
              name={isDarkMode ? 'moon' : 'sunny'}
              size={20}
              color={theme.primary}
            />
            <Text style={[styles.settingLabel, { color: theme.text }]}>{t('profile.darkMode')}</Text>
          </View>
          <Switch
            value={isDarkMode}
            onValueChange={toggleTheme}
            trackColor={{ false: colors.neutral[300], true: colors.primary[300] }}
            thumbColor={isDarkMode ? colors.primary[500] : '#f4f3f4'}
          />
        </View>
      </Card>

      {/* Push Notifications Toggle */}
      <Card style={[styles.settingCard, { backgroundColor: theme.surface }]}>
        <View style={styles.settingRow}>
          <View style={styles.settingLeft}>
            <Ionicons name="notifications-outline" size={20} color={theme.primary} />
            <Text style={[styles.settingLabel, { color: theme.text }]}>{t('profile.notifications')}</Text>
          </View>
          {notificationsLoading ? (
            <ActivityIndicator size="small" color={theme.primary} />
          ) : (
            <Switch
              value={notificationsEnabled}
              onValueChange={handleNotificationToggle}
              trackColor={{ false: colors.neutral[300], true: colors.primary[300] }}
              thumbColor={notificationsEnabled ? colors.primary[500] : '#f4f3f4'}
            />
          )}
        </View>
      </Card>

      {/* Idioma (12 idiomas) */}
      <Card style={[styles.settingCard, { backgroundColor: theme.surface }]}>
        <LanguagePicker theme={theme} />
      </Card>

      {/* Menu */}
      <Card style={[styles.menuCard, { backgroundColor: theme.surface }]}>
        {menuItems.map((item, index) => (
          <TouchableOpacity
            key={item.id}
            style={[
              styles.menuItem,
              index < menuItems.length - 1 && {
                borderBottomWidth: 1,
                borderBottomColor: theme.border,
              },
            ]}
            onPress={() => handleMenuPress(item.id)}
          >
            <View style={[styles.menuIcon, { backgroundColor: item.color + '15' }]}>
              <Ionicons name={item.icon} size={20} color={item.color} />
            </View>
            <Text style={[styles.menuLabel, { color: theme.text }]}>{item.label}</Text>
            <Ionicons name={directionalIcon('chevron-forward')} size={18} color={theme.textDisabled} />
          </TouchableOpacity>
        ))}
      </Card>

      {/* Logout */}
      <TouchableOpacity style={styles.logoutButton} onPress={handleLogout}>
        <Ionicons name="log-out-outline" size={20} color={colors.error[500]} />
        <Text style={styles.logoutText}>{t('profile.logout')}</Text>
      </TouchableOpacity>

      {/* Version */}
      <Text style={[styles.version, { color: theme.textDisabled }]}>
        {t('profile.versionClient', { version: APP_VERSION })}
      </Text>

      <DeleteAccountModal
        visible={showDelete}
        theme={theme}
        onClose={() => setShowDelete(false)}
        onDeleted={() => {
          setShowDelete(false);
          logout();
        }}
      />

      <View style={{ height: 40 }} />

      <Modal
        visible={activeSection !== null}
        transparent
        animationType="slide"
        onRequestClose={() => setActiveSection(null)}
      >
        <TouchableOpacity
          style={styles.modalOverlay}
          activeOpacity={1}
          onPress={() => setActiveSection(null)}
        >
          <View style={[styles.modalContent, { backgroundColor: theme.surface }]}>
            <View style={styles.modalHeader}>
              <Text style={[styles.modalTitle, { color: theme.text }]}>
                {activeSection === 'payments' ? t('profile.paymentMethods') : t('profile.taxData')}
              </Text>
              <TouchableOpacity onPress={() => setActiveSection(null)}>
                <Ionicons name="close" size={22} color={theme.textSecondary} />
              </TouchableOpacity>
            </View>
            {sectionLoading ? (
              <ActivityIndicator size="small" color={theme.primary} style={styles.sectionLoader} />
            ) : sectionError ? (
              <Text style={[styles.sectionError, { color: colors.error[500] }]}>{sectionError}</Text>
            ) : (
              renderSectionContent()
            )}
          </View>
        </TouchableOpacity>
      </Modal>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
  },
  contentContainer: {
    paddingBottom: spacing[10],
  },
  profileHeader: {
    alignItems: 'center',
    paddingTop: spacing[12],
    paddingBottom: spacing[8],
    borderBottomLeftRadius: borderRadius.xl,
    borderBottomRightRadius: borderRadius.xl,
  },
  profileName: {
    fontSize: typography.fontSize.xl,
    fontWeight: '700',
    color: '#fff',
    marginTop: spacing[3],
  },
  profileCompany: {
    fontSize: typography.fontSize.sm,
    color: 'rgba(255,255,255,0.7)',
    marginTop: 2,
  },
  infoCard: {
    marginHorizontal: spacing[4],
    ...shadows.md,
  },
  infoRow: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingVertical: spacing[3],
    gap: spacing[3],
  },
  infoLabel: {
    fontSize: typography.fontSize.sm,
    width: 70,
  },
  infoValue: {
    fontSize: typography.fontSize.sm,
    fontWeight: '500',
    flex: 1,
    textAlign: 'right',
  },
  statsRow: {
    flexDirection: 'row',
    paddingHorizontal: spacing[4],
    gap: spacing[3],
    marginTop: spacing[4],
  },
  statCard: {
    flex: 1,
    alignItems: 'center',
    paddingVertical: spacing[4],
  },
  statNumber: {
    fontSize: typography.fontSize.xl,
    fontWeight: '800',
    marginBottom: 4,
  },
  statLabel: {
    fontSize: typography.fontSize.xs,
  },
  settingCard: {
    marginHorizontal: spacing[4],
    marginTop: spacing[4],
  },
  settingRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  settingLeft: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[3],
  },
  settingLabel: {
    fontSize: typography.fontSize.base,
    fontWeight: '500',
  },
  menuCard: {
    marginHorizontal: spacing[4],
    marginTop: spacing[4],
    padding: 0,
  },
  menuItem: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: spacing[4],
    paddingVertical: spacing[4],
    gap: spacing[3],
  },
  menuIcon: {
    width: 36,
    height: 36,
    borderRadius: 10,
    alignItems: 'center',
    justifyContent: 'center',
  },
  menuLabel: {
    fontSize: typography.fontSize.base,
    fontWeight: '500',
    flex: 1,
  },
  logoutButton: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: spacing[2],
    marginHorizontal: spacing[4],
    marginTop: spacing[6],
    paddingVertical: spacing[4],
    borderRadius: borderRadius.lg,
    borderWidth: 1,
    borderColor: colors.error[200],
    backgroundColor: colors.error[50],
  },
  logoutText: {
    fontSize: typography.fontSize.base,
    fontWeight: '600',
    color: colors.error[500],
  },
  version: {
    textAlign: 'center',
    fontSize: typography.fontSize.xs,
    marginTop: spacing[4],
  },
  modalOverlay: {
    flex: 1,
    justifyContent: 'flex-end',
    backgroundColor: 'rgba(0,0,0,0.5)',
  },
  modalContent: {
    borderTopLeftRadius: borderRadius.xl,
    borderTopRightRadius: borderRadius.xl,
    padding: spacing[6],
    maxHeight: '75%',
  },
  modalHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: spacing[4],
  },
  modalTitle: {
    fontSize: typography.fontSize.xl,
    fontWeight: '700',
  },
  sectionLoader: {
    paddingVertical: spacing[8],
  },
  sectionItem: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[3],
    paddingVertical: spacing[3],
    borderBottomWidth: 1,
  },
  sectionItemBody: {
    flex: 1,
  },
  sectionItemTitle: {
    fontSize: typography.fontSize.base,
    fontWeight: '600',
  },
  sectionItemSubtitle: {
    fontSize: typography.fontSize.sm,
    marginTop: 2,
  },
  sectionLabel: {
    fontSize: typography.fontSize.xs,
    marginBottom: 2,
  },
  sectionEmpty: {
    fontSize: typography.fontSize.sm,
    textAlign: 'center',
    paddingVertical: spacing[8],
  },
  sectionError: {
    fontSize: typography.fontSize.sm,
    textAlign: 'center',
    paddingVertical: spacing[8],
  },
});
