/**
 * @module hooks/useAuth
 * @description Authentication hook providing user state, login, logout, and token management.
 * Auth state is kept in a module-level snapshot shared by every hook instance so that
 * login/logout performed in any screen is immediately reflected app-wide.
 */

import { useState, useEffect, useCallback } from 'react';
import {
  setToken,
  getToken,
  setRefreshToken,
  getRefreshToken,
  setUserData,
  getUserData,
  logout as clearAuth,
} from '../auth';
import { post } from '../api';
import { onSessionExpired } from '../session';
import { t } from '../i18n-core';
import { setMoneda, setUnidades } from '../formatters';

/** @type {{token: string|null, user: object|null, isLoading: boolean}} */
let snapshot = { token: null, user: null, isLoading: true };
const listeners = new Set();

function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function emit() {
  listeners.forEach((listener) => listener());
}

export default function useAuth() {
  const [state, setState] = useState(() => ({ ...snapshot }));

  useEffect(() => {
    const unsubscribe = subscribe(() => setState({ ...snapshot }));
    const unsubscribeExpired = onSessionExpired(() => {
      snapshot = { token: null, user: null, isLoading: false };
      setState({ ...snapshot });
    });
    let cancelled = false;

    (async () => {
      try {
        const storedToken = await getToken();
        const storedUser = await getUserData();
        if (cancelled) return;
        setMoneda(storedUser && storedUser.moneda);
        setUnidades(storedUser && storedUser.unidades);
        snapshot = {
          token: storedToken || null,
          user: storedUser || null,
          isLoading: false,
        };
      } catch (error) {
        console.error('Failed to load stored auth:', error);
        if (cancelled) return;
        snapshot = { token: null, user: null, isLoading: false };
      }
      setState({ ...snapshot });
    })();

    return () => {
      cancelled = true;
      unsubscribe();
      unsubscribeExpired();
    };
  }, []);

  const login = useCallback(async (identifier, password) => {
    try {
      const response = await post('/api/auth/login', { user: identifier, pass: password }, false);
      if (!response?.success || !response?.token) {
        // El servidor responde en espanol; la app muestra el texto en el idioma activo.
        const failure = new Error(t('apiError.LOGIN_FAILED'));
        failure.code = 'LOGIN_FAILED';
        failure.serverMessage = response?.error || null;
        throw failure;
      }
      const userData = response.data || {};
      setMoneda(userData.moneda);
      setUnidades(userData.unidades);
      await setToken(response.token);
      if (response.refresh_token) await setRefreshToken(response.refresh_token);
      await setUserData(userData);
      snapshot = { token: response.token, user: userData, isLoading: false };
      emit();
    } catch (error) {
      throw error;
    }
  }, []);

  const logout = useCallback(async () => {
    // Invalida el token tambien en el servidor (antes solo se borraba del
    // telefono y seguia sirviendo hasta expirar).
    try {
      const refreshToken = await getRefreshToken();
      await post('/api/auth/logout', { refresh_token: refreshToken || '' });
    } catch (error) {
      console.error('Logout API error:', error);
    }
    try {
      await clearAuth();
    } catch (error) {
      console.error('Logout error:', error);
    } finally {
      snapshot = { token: null, user: null, isLoading: false };
      emit();
    }
  }, []);

  return {
    user: state.user,
    token: state.token,
    login,
    logout,
    isLoading: state.isLoading,
    isAuthenticated: !!state.token && !!state.user,
  };
}
