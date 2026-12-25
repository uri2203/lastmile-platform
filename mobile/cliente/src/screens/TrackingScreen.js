import React, { useState, useEffect, useCallback } from 'react';
import {
  View,
  Text,
  StyleSheet,
  FlatList,
  TouchableOpacity,
  TextInput,
  ActivityIndicator,
  RefreshControl,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useTheme } from '../theme-context';
import Card from '../shared/components/Card';
import Badge from '../shared/components/Badge';
import EmptyState from '../shared/components/EmptyState';
import { get } from '../shared/api';
import { formatRelativeTime, formatDateTime, truncate } from '../shared/formatters';
import { colors, typography, spacing, borderRadius, shadows } from '../shared/theme';
import { useI18n } from '../shared/i18n';
import { localizedError } from '../shared/errors';

export default function TrackingScreen({ navigation }) {
  const { theme } = useTheme();
  const [searchQuery, setSearchQuery] = useState('');
  const [shipments, setShipments] = useState([]);
  const [filtered, setFiltered] = useState([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState(null);
  const { t } = useI18n();

  const fetchShipments = useCallback(async () => {
    try {
      setError(null);
      const data = await get('/api/shipments');
      const list = Array.isArray(data) ? data : data?.shipments || data?.data || [];
      const sorted = [...list].sort(
        (a, b) => new Date(b.created_at || 0).getTime() - new Date(a.created_at || 0).getTime()
      );
      setShipments(sorted);
      setFiltered(sorted);
    } catch (err) {
      // Se guarda el error y se traduce al pintar (si cambia el idioma, cambia el texto).
      setError(err || {});
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchShipments();
  }, [fetchShipments]);

  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    await fetchShipments();
    setRefreshing(false);
  }, [fetchShipments]);

  useEffect(() => {
    if (!searchQuery.trim()) {
      setFiltered(shipments);
      return;
    }
    const q = searchQuery.toLowerCase();
    const result = shipments.filter(
      (s) =>
        (s.tracking_number || '').toLowerCase().includes(q) ||
        (s.folio || '').toLowerCase().includes(q) ||
        (s.id || '').toString().includes(q) ||
        (s.destination_address || '').toLowerCase().includes(q) ||
        (s.origin_address || '').toLowerCase().includes(q)
    );
    setFiltered(result);
  }, [searchQuery, shipments]);

  const getStatusIcon = (status) => {
    switch (status) {
      case 'PENDIENTE': return 'time-outline';
      case 'ASIGNADO': return 'person-outline';
      case 'EN_RUTA': return 'car-outline';
      case 'ENTREGADO': return 'checkmark-circle-outline';
      case 'CANCELADO': return 'close-circle-outline';
      default: return 'help-circle-outline';
    }
  };

  const renderItem = ({ item }) => (
    <Card
      style={[styles.shipmentCard, { backgroundColor: theme.surface }]}
      onPress={() =>
        navigation.navigate('ShipmentDetail', { shipmentId: item.id || item._id })
      }
    >
      <View style={styles.cardHeader}>
        <View style={styles.trackingRow}>
          <Ionicons name={getStatusIcon(item.status)} size={20} color={theme.primary} />
          <Text style={[styles.trackingNumber, { color: theme.text }]}>
            {item.tracking_number || item.folio || '—'}
          </Text>
        </View>
        <Badge status={item.status || 'PENDIENTE'} size="sm" />
      </View>

      <View style={styles.routeContainer}>
        <View style={styles.routePoint}>
          <View style={[styles.routeDot, { backgroundColor: colors.primary[500] }]} />
          <Text style={[styles.routeText, { color: theme.text }]} numberOfLines={1}>
            {truncate(item.origin_address || item.origen || t('shipment.origin'), 30)}
          </Text>
        </View>
        <View style={styles.routeLine} />
        <View style={styles.routePoint}>
          <View style={[styles.routeDot, { backgroundColor: colors.success[500] }]} />
          <Text style={[styles.routeText, { color: theme.text }]} numberOfLines={1}>
            {truncate(item.destination_address || item.destino || t('shipment.destination'), 30)}
          </Text>
        </View>
      </View>

      <View style={styles.cardFooter}>
        <View style={styles.deliveryInfo}>
          <Ionicons name="time-outline" size={14} color={theme.textSecondary} />
          <Text style={[styles.deliveryTime, { color: theme.textSecondary }]}>
            {item.estimated_delivery
              ? t('tracking.eta', { date: formatDateTime(item.estimated_delivery) || truncate(String(item.estimated_delivery), 16) })
              : t('tracking.noEta')}
          </Text>
        </View>
        <Text style={[styles.lastUpdate, { color: theme.textDisabled }]}>
          {formatRelativeTime(item.updated_at || item.created_at)}
        </Text>
      </View>
    </Card>
  );

  return (
    <View style={[styles.container, { backgroundColor: theme.background }]}>
      {/* Header */}
      <View style={styles.header}>
        <Text style={[styles.headerTitle, { color: theme.text }]}>{t('tracking.title')}</Text>
        <Text style={[styles.headerSubtitle, { color: theme.textSecondary }]}>
          {t('shipments.count', { count: filtered.length })}
        </Text>
      </View>

      {/* Search Bar */}
      <View style={styles.searchContainer}>
        <View style={[styles.searchBar, { backgroundColor: theme.surface, borderColor: theme.border }]}>
          <Ionicons name="search" size={20} color={theme.textSecondary} />
          <TextInput
            style={[styles.searchInput, { color: theme.text }]}
            placeholder={t('tracking.searchPlaceholder')}
            placeholderTextColor={theme.textDisabled}
            value={searchQuery}
            onChangeText={setSearchQuery}
            returnKeyType="search"
          />
          {searchQuery.length > 0 && (
            <TouchableOpacity onPress={() => setSearchQuery('')}>
              <Ionicons name="close-circle" size={20} color={theme.textSecondary} />
            </TouchableOpacity>
          )}
        </View>
      </View>

      {/* List */}
      {loading ? (
        <View style={styles.loadingContainer}>
          <ActivityIndicator size="large" color={theme.primary} />
        </View>
      ) : error ? (
        <EmptyState
          icon={<Ionicons name="cloud-offline-outline" size={64} color={colors.error[400]} />}
          title={t('tracking.connectionError')}
          subtitle={localizedError(error, 'tracking.loadError')}
          actionLabel={t('common.retry')}
          onAction={fetchShipments}
        />
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={<Ionicons name="cube-outline" size={64} color={theme.textDisabled} />}
          title={searchQuery ? t('tracking.noResults') : t('shipments.emptyTitle')}
          subtitle={searchQuery ? t('tracking.noResultsBody') : t('tracking.emptyBody')}
        />
      ) : (
        <FlatList
          data={filtered}
          keyExtractor={(item, index) =>
            String(item.id ?? item._id ?? item.tracking_number ?? item.folio ?? index)
          }
          renderItem={renderItem}
          contentContainerStyle={styles.listContent}
          refreshControl={
            <RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={theme.primary} />
          }
          showsVerticalScrollIndicator={false}
        />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
  },
  header: {
    paddingHorizontal: spacing[4],
    paddingTop: spacing[10],
    paddingBottom: spacing[3],
  },
  headerTitle: {
    fontSize: typography.fontSize['2xl'],
    fontWeight: '700',
  },
  headerSubtitle: {
    fontSize: typography.fontSize.sm,
    marginTop: 2,
  },
  searchContainer: {
    paddingHorizontal: spacing[4],
    marginBottom: spacing[3],
  },
  searchBar: {
    flexDirection: 'row',
    alignItems: 'center',
    borderWidth: 1.5,
    borderRadius: borderRadius.md,
    paddingHorizontal: spacing[3],
    height: 48,
    gap: spacing[2],
  },
  searchInput: {
    flex: 1,
    fontSize: typography.fontSize.base,
  },
  loadingContainer: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  listContent: {
    paddingHorizontal: spacing[4],
    paddingBottom: spacing[10],
  },
  shipmentCard: {
    marginBottom: spacing[3],
  },
  cardHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: spacing[3],
  },
  trackingRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[2],
  },
  trackingNumber: {
    fontSize: typography.fontSize.base,
    fontWeight: '700',
  },
  routeContainer: {
    marginBottom: spacing[3],
  },
  routePoint: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[2],
  },
  routeDot: {
    width: 8,
    height: 8,
    borderRadius: 4,
  },
  routeText: {
    fontSize: typography.fontSize.sm,
    flex: 1,
  },
  routeLine: {
    width: 2,
    height: 16,
    backgroundColor: colors.neutral[200],
    marginLeft: 3,
    marginVertical: 2,
  },
  cardFooter: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  deliveryInfo: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
  },
  deliveryTime: {
    fontSize: typography.fontSize.xs,
  },
  lastUpdate: {
    fontSize: typography.fontSize.xs,
  },
});
