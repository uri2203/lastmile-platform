import React, { useState, useRef, useEffect } from 'react';
import {
  View,
  Text,
  StyleSheet,
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  TouchableOpacity,
  Animated,
  Dimensions,
  Alert,
  Linking,
} from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { Ionicons } from '@expo/vector-icons';
import useAuth from '../hooks/useAuth';
import Input from '../shared/components/Input';
import Button from '../shared/components/Button';
import { post } from '../shared/api';
import { API_BASE_URL } from '../shared/constants';
import { formatRFC } from '../shared/formatters';
import { validateEmail, validatePassword, validateRequired, validateRFC } from '../shared/validators';
import { colors, typography, spacing, borderRadius, shadows } from '../shared/theme';

const { width, height } = Dimensions.get('window');

export default function LoginScreen() {
  const { login, isLoading } = useAuth();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [emailError, setEmailError] = useState('');
  const [passwordError, setPasswordError] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [loginLoading, setLoginLoading] = useState(false);
  const [loginError, setLoginError] = useState('');

  const [showRegister, setShowRegister] = useState(false);
  const [registerName, setRegisterName] = useState('');
  const [registerRfc, setRegisterRfc] = useState('');
  const [registerEmail, setRegisterEmail] = useState('');
  const [registerPassword, setRegisterPassword] = useState('');
  const [registerErrors, setRegisterErrors] = useState({});
  const [registerLoading, setRegisterLoading] = useState(false);
  const [registerError, setRegisterError] = useState('');

  const fadeAnim = useRef(new Animated.Value(0)).current;
  const slideAnim = useRef(new Animated.Value(30)).current;
  const logoScale = useRef(new Animated.Value(0.8)).current;

  useEffect(() => {
    Animated.parallel([
      Animated.timing(fadeAnim, {
        toValue: 1,
        duration: 800,
        useNativeDriver: true,
      }),
      Animated.timing(slideAnim, {
        toValue: 0,
        duration: 800,
        useNativeDriver: true,
      }),
      Animated.spring(logoScale, {
        toValue: 1,
        friction: 4,
        useNativeDriver: true,
      }),
    ]).start();
  }, []);

  const validateForm = () => {
    let valid = true;
    setLoginError('');

    if (!email || !email.trim()) {
      setEmailError('El usuario es requerido');
      valid = false;
    } else {
      setEmailError('');
    }

    if (!password || password.length < 4) {
      setPasswordError('La contraseña es requerida');
      valid = false;
    } else {
      setPasswordError('');
    }

    return valid;
  };

  const handleLogin = async () => {
    if (!validateForm()) return;

    setLoginLoading(true);
    setLoginError('');
    try {
      await login(email.trim(), password);
    } catch (error) {
      const message =
        error?.data?.message ||
        error?.message ||
        'Error al iniciar sesión. Verifica tus credenciales.';
      setLoginError(message);
    } finally {
      setLoginLoading(false);
    }
  };

  const handleCreateAccount = () => {
    setLoginError('');
    setRegisterError('');
    setRegisterErrors({});
    setShowRegister(true);
  };

  const validateRegister = () => {
    const errors = {};
    const nameCheck = validateRequired(registerName, 'El nombre');
    if (!nameCheck.valid) errors.name = nameCheck.error;
    const emailCheck = validateEmail(registerEmail);
    if (!emailCheck.valid) errors.email = emailCheck.error;
    const rfcCheck = validateRFC(registerRfc);
    if (!rfcCheck.valid) errors.rfc = rfcCheck.error;
    const passwordCheck = validatePassword(registerPassword);
    if (!passwordCheck.valid) errors.password = passwordCheck.error;
    setRegisterErrors(errors);
    return Object.keys(errors).length === 0;
  };

  const handleRegister = async () => {
    if (!validateRegister()) return;

    setRegisterLoading(true);
    setRegisterError('');
    const identifier = registerEmail.trim();
    try {
      const response = await post(
        '/api/mobile/client/register',
        {
          nombre: registerName.trim(),
          rfc: formatRFC(registerRfc),
          email: identifier,
          password: registerPassword,
        },
        false
      );

      if (response?.success === false) {
        throw new Error(response.error || 'No se pudo crear la cuenta.');
      }

      try {
        await login(response?.login || identifier, registerPassword);
      } catch (loginErr) {
        if (loginErr?.data?.email_verification_required || loginErr?.status === 403) {
          setShowRegister(false);
          setLoginError('Cuenta creada. Verifica tu correo antes de iniciar sesión.');
          return;
        }
        throw loginErr;
      }
    } catch (error) {
      if (!error?.status && !error?.data?.email_verification_required) {
        Alert.alert(
          'Registro',
          error?.message || 'No se pudo completar el registro. Intenta de nuevo.'
        );
      }
      setRegisterError(
        error?.data?.message ||
          error?.message ||
          'No se pudo completar el registro. Intenta de nuevo.'
      );
    } finally {
      setRegisterLoading(false);
    }
  };

  return (
    <View style={styles.container}>
      <LinearGradient
        colors={['#312e81', '#4f46e5', '#6366f1']}
        style={styles.gradient}
        start={{ x: 0, y: 0 }}
        end={{ x: 1, y: 1 }}
      >
        <KeyboardAvoidingView
          style={styles.flex}
          behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
        >
          <ScrollView
            contentContainerStyle={styles.scrollContent}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
          >
            <Animated.View
              style={[
                styles.content,
                {
                  opacity: fadeAnim,
                  transform: [{ translateY: slideAnim }],
                },
              ]}
            >
              <Animated.View
                style={[styles.logoContainer, { transform: [{ scale: logoScale }] }]}
              >
                <View style={styles.logo}>
                  <Ionicons name="cube" size={40} color="#ffffff" />
                </View>
                <Text style={styles.appName}>Last Mile</Text>
                <Text style={styles.appSubtitle}>Tu plataforma de delivery</Text>
              </Animated.View>

              {!showRegister ? (
                <View style={styles.formCard}>
                  <Text style={styles.formTitle}>Iniciar Sesión</Text>
                  <Text style={styles.formSubtitle}>
                    Ingresa tus credenciales para continuar
                  </Text>

                  {loginError ? (
                    <View style={styles.errorBanner}>
                      <Ionicons name="alert-circle" size={18} color={colors.error[600]} />
                      <Text style={styles.errorBannerText}>{loginError}</Text>
                    </View>
                  ) : null}

                  <Input
                    label="Usuario"
                    value={email}
                    onChangeText={(text) => {
                      setEmail(text);
                      if (emailError) setEmailError('');
                      if (loginError) setLoginError('');
                    }}
                    placeholder="Tu usuario"
                    error={emailError}
                    autoCapitalize="none"
                    autoCorrect={false}
                    icon={<Ionicons name="person-outline" size={20} color={colors.neutral[400]} />}
                    required
                  />

                  <Input
                    label="Contraseña"
                    value={password}
                    onChangeText={(text) => {
                      setPassword(text);
                      if (passwordError) setPasswordError('');
                      if (loginError) setLoginError('');
                    }}
                    placeholder="Ingresa tu contraseña"
                    error={passwordError}
                    secureTextEntry={!showPassword}
                    icon={<Ionicons name="lock-closed-outline" size={20} color={colors.neutral[400]} />}
                    rightIcon={
                      <TouchableOpacity onPress={() => setShowPassword(!showPassword)}>
                        <Ionicons
                          name={showPassword ? 'eye-off-outline' : 'eye-outline'}
                          size={20}
                          color={colors.neutral[400]}
                        />
                      </TouchableOpacity>
                    }
                    required
                  />

                  <Button
                    title="Iniciar Sesión"
                    onPress={handleLogin}
                    loading={loginLoading}
                    disabled={loginLoading}
                    size="lg"
                    style={styles.loginButton}
                  />

                  <TouchableOpacity style={styles.createAccountLink} onPress={handleCreateAccount}>
                    <Text style={styles.createAccountText}>
                      ¿No tienes cuenta?{' '}
                      <Text style={styles.createAccountBold}>Crear cuenta</Text>
                    </Text>
                  </TouchableOpacity>
                </View>
              ) : (
                <View style={styles.formCard}>
                  <Text style={styles.formTitle}>Crear cuenta</Text>
                  <Text style={styles.formSubtitle}>
                    Regístrate para comenzar a enviar paquetes
                  </Text>

                  {registerError ? (
                    <View style={styles.errorBanner}>
                      <Ionicons name="alert-circle" size={18} color={colors.error[600]} />
                      <Text style={styles.errorBannerText}>{registerError}</Text>
                    </View>
                  ) : null}

                  <Input
                    label="Nombre"
                    value={registerName}
                    onChangeText={(text) => {
                      setRegisterName(text);
                      setRegisterErrors((prev) => ({ ...prev, name: '' }));
                    }}
                    placeholder="Nombre completo o empresa"
                    error={registerErrors.name}
                    icon={<Ionicons name="person-outline" size={20} color={colors.neutral[400]} />}
                    required
                  />

                  <Input
                    label="Email"
                    value={registerEmail}
                    onChangeText={(text) => {
                      setRegisterEmail(text);
                      setRegisterErrors((prev) => ({ ...prev, email: '' }));
                    }}
                    placeholder="correo@ejemplo.com"
                    error={registerErrors.email}
                    keyboardType="email-address"
                    autoCapitalize="none"
                    autoCorrect={false}
                    icon={<Ionicons name="mail-outline" size={20} color={colors.neutral[400]} />}
                    required
                  />

                  <Input
                    label="RFC"
                    value={registerRfc}
                    onChangeText={(text) => {
                      setRegisterRfc(text);
                      setRegisterErrors((prev) => ({ ...prev, rfc: '' }));
                    }}
                    placeholder="RFC de la empresa"
                    error={registerErrors.rfc}
                    autoCapitalize="characters"
                    icon={<Ionicons name="document-text-outline" size={20} color={colors.neutral[400]} />}
                    required
                  />

                  <Input
                    label="Contraseña"
                    value={registerPassword}
                    onChangeText={(text) => {
                      setRegisterPassword(text);
                      setRegisterErrors((prev) => ({ ...prev, password: '' }));
                    }}
                    placeholder="Mínimo 8 caracteres, mayúscula y número"
                    error={registerErrors.password}
                    secureTextEntry={!showPassword}
                    icon={<Ionicons name="lock-closed-outline" size={20} color={colors.neutral[400]} />}
                    rightIcon={
                      <TouchableOpacity onPress={() => setShowPassword(!showPassword)}>
                        <Ionicons
                          name={showPassword ? 'eye-off-outline' : 'eye-outline'}
                          size={20}
                          color={colors.neutral[400]}
                        />
                      </TouchableOpacity>
                    }
                    required
                  />

                  <Button
                    title="Crear cuenta"
                    onPress={handleRegister}
                    loading={registerLoading}
                    disabled={registerLoading}
                    size="lg"
                    style={styles.loginButton}
                  />

                  <TouchableOpacity
                    style={styles.createAccountLink}
                    onPress={() => {
                      setShowRegister(false);
                      setRegisterError('');
                      setLoginError('');
                    }}
                  >
                    <Text style={styles.createAccountText}>
                      ¿Ya tienes cuenta?{' '}
                      <Text style={styles.createAccountBold}>Inicia sesión</Text>
                    </Text>
                  </TouchableOpacity>
                </View>
              )}

              <View style={styles.footer}>
                <Ionicons name="shield-checkmark" size={16} color="rgba(255,255,255,0.6)" />
                <Text style={styles.footerText}>
                  Conexión segura con Last Mile Platform
                </Text>
              </View>
              <TouchableOpacity
                onPress={() => Linking.openURL(`${API_BASE_URL}/legal/aviso-privacidad.html`)}
                style={styles.privacyLink}
              >
                <Text style={styles.privacyText}>Aviso de Privacidad</Text>
              </TouchableOpacity>
            </Animated.View>
          </ScrollView>
        </KeyboardAvoidingView>
      </LinearGradient>
    </View>
  );
}

const styles = StyleSheet.create({
  privacyLink: {
    alignSelf: 'center',
    marginTop: spacing[4],
    padding: spacing[2],
  },
  privacyText: {
    fontSize: typography.fontSize.sm,
    color: 'rgba(255,255,255,0.85)',
    textDecorationLine: 'underline',
  },
  container: {
    flex: 1,
  },
  gradient: {
    flex: 1,
  },
  flex: {
    flex: 1,
  },
  scrollContent: {
    flexGrow: 1,
    justifyContent: 'center',
    paddingHorizontal: spacing[6],
    paddingVertical: spacing[10],
  },
  content: {
    alignItems: 'center',
  },
  logoContainer: {
    alignItems: 'center',
    marginBottom: spacing[8],
  },
  logo: {
    width: 88,
    height: 88,
    borderRadius: 22,
    backgroundColor: 'rgba(255,255,255,0.15)',
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: spacing[4],
    borderWidth: 2,
    borderColor: 'rgba(255,255,255,0.2)',
  },
  appName: {
    fontSize: typography.fontSize['3xl'],
    fontWeight: '800',
    color: '#ffffff',
    letterSpacing: -0.5,
  },
  appSubtitle: {
    fontSize: typography.fontSize.lg,
    fontWeight: '500',
    color: 'rgba(255,255,255,0.7)',
    marginTop: -2,
  },
  formCard: {
    backgroundColor: '#ffffff',
    borderRadius: borderRadius.xl,
    padding: spacing[6],
    width: '100%',
    ...shadows.xl,
  },
  formTitle: {
    fontSize: typography.fontSize['2xl'],
    fontWeight: '700',
    color: colors.neutral[900],
    marginBottom: spacing[1],
  },
  formSubtitle: {
    fontSize: typography.fontSize.sm,
    color: colors.neutral[500],
    marginBottom: spacing[6],
  },
  errorBanner: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.error[50],
    borderRadius: borderRadius.md,
    padding: spacing[3],
    marginBottom: spacing[4],
    borderWidth: 1,
    borderColor: colors.error[100],
  },
  errorBannerText: {
    fontSize: typography.fontSize.sm,
    color: colors.error[600],
    marginLeft: spacing[2],
    flex: 1,
  },
  loginButton: {
    width: '100%',
    marginTop: spacing[2],
  },
  createAccountLink: {
    marginTop: spacing[5],
    alignItems: 'center',
  },
  createAccountText: {
    fontSize: typography.fontSize.sm,
    color: colors.neutral[500],
  },
  createAccountBold: {
    color: colors.primary[500],
    fontWeight: '700',
  },
  footer: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: spacing[6],
  },
  footerText: {
    fontSize: typography.fontSize.xs,
    color: 'rgba(255,255,255,0.6)',
    marginLeft: spacing[2],
  },
});
