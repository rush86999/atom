/**
 * AuthNavigator - Authentication Flow Navigation
 *
 * Manages the authentication flow including:
 * - Login, Register, Forgot Password, Biometric Authentication screens
 * - Conditional rendering based on authentication state
 * - Loading state during token validation
 * - Deep linking support for auth screens
 */

import React, { useEffect, useState } from 'react';
import {
  NavigationContainer,
  LinkingOptions,
  NavigatorScreenParams,
} from '@react-navigation/native';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import { ActivityIndicator, View, StyleSheet, StatusBar } from 'react-native';
import * as Linking from 'expo-linking';

// Context
import { useAuth } from '../contexts/AuthContext';

// Screen Imports
import { LoginScreen, RegisterScreen, ForgotPasswordScreen, BiometricAuthScreen } from '../screens/auth';
import { AppNavigator } from './AppNavigator';

const Stack = createNativeStackNavigator<AuthStackParamList>();

/**
 * Navigation Types
 */
export type AuthStackParamList = {
  Login: undefined;
  Register: undefined;
  ForgotPassword: undefined;
  BiometricAuth: { onSuccessNavigate?: string };
  Main: undefined;
};

export type MainTabParamList = {
  WorkflowsTab: undefined;
  AnalyticsTab: undefined;
  AgentsTab: undefined;
  ChatTab: undefined;
  SettingsTab: undefined;
};

type WorkflowTabLinkingParamList = {
  WorkflowsList: undefined;
  WorkflowDetail: { workflowId: string };
  WorkflowTrigger: { workflowId: string; workflowName?: string };
  ExecutionProgress: { executionId: string };
  WorkflowLogs: { executionId: string };
};

type AgentTabLinkingParamList = {
  AgentList: undefined;
  AgentChat: { agentId: string };
};

type ChatTabLinkingParamList = {
  ChatTab: undefined;
  AgentChat: { conversationId: string };
};

type MainLinkingParamList = {
  WorkflowsTab: NavigatorScreenParams<WorkflowTabLinkingParamList>;
  AnalyticsTab: undefined;
  AgentsTab: NavigatorScreenParams<AgentTabLinkingParamList>;
  ChatTab: NavigatorScreenParams<ChatTabLinkingParamList>;
  SettingsTab: undefined;
};

type AuthLinkingParamList = Omit<AuthStackParamList, 'Main'> & {
  Main: NavigatorScreenParams<MainLinkingParamList>;
};

/**
 * Loading Screen
 */
const LoadingScreen: React.FC = () => (
  <View style={styles.loadingContainer}>
    <StatusBar barStyle="default" />
    <ActivityIndicator size="large" color="#2196F3" />
  </View>
);

/**
 * Linking configuration for deep links
 *
 * Supported deep link patterns:
 * - Auth: atom://auth/login, atom://auth/register, atom://auth/reset, atom://auth/biometric
 * - Main: atom://workflows, atom://analytics, atom://agents, atom://chat, atom://settings
 * - Workflows: atom://workflow/{workflow_id}, atom://workflow/{workflow_id}/trigger
 * - Executions: atom://execution/{execution_id}, atom://execution/{execution_id}/logs
 * - Agents: atom://agent/{agent_id}
 * - Conversations: atom://chat/{conversation_id}
 *
 * Every path maps to a registered screen in the Main tab hierarchy.
 * There are no root-level resource aliases (and no Canvas screen is registered).
 *
 * Also supports HTTPS links: https://atom.ai/...
 */
export const linking: LinkingOptions<AuthLinkingParamList> = {
  prefixes: ['atom://', 'https://atom.ai'],
  config: {
    screens: {
      // Auth screens
      Login: {
        path: 'auth/login',
      },
      Register: {
        path: 'auth/register',
      },
      ForgotPassword: {
        path: 'auth/reset',
      },
      BiometricAuth: {
        path: 'auth/biometric',
      },

      // Main app screens with nested navigation
      Main: {
        screens: {
          // Workflows tab
          WorkflowsTab: {
            screens: {
              WorkflowsList: {
                path: 'workflows',
              },
              WorkflowDetail: {
                path: 'workflow/:workflowId',
              },
              WorkflowTrigger: {
                path: 'workflow/:workflowId/trigger',
              },
              ExecutionProgress: {
                path: 'execution/:executionId',
              },
              WorkflowLogs: {
                path: 'execution/:executionId/logs',
              },
            },
          },

          // Analytics tab
          AnalyticsTab: {
            path: 'analytics',
          },

          // Agents tab
          AgentsTab: {
            screens: {
              AgentList: {
                path: 'agents',
              },
              AgentChat: {
                path: 'agent/:agentId',
              },
            },
          },

          // Chat tab
          ChatTab: {
            screens: {
              ChatTab: {
                path: 'chat',
              },
              AgentChat: {
                path: 'chat/:conversationId',
              },
            },
          },

          // Settings tab
          SettingsTab: {
            path: 'settings',
          },
        },
      },
    },
  },
};

/**
 * Authenticated app screen.
 *
 * AppNavigator owns a NavigationContainer by default for standalone callers.
 * AuthNavigator already owns the root container (and its linking config), so
 * mount the authenticated tabs without a nested container.
 */
const MainAppNavigator: React.FC = () => (
  <AppNavigator withNavigationContainer={false} />
);

/**
 * AuthNavigator Component
 *
 * Conditionally renders auth flow or main app based on authentication state
 */
export const AuthNavigator: React.FC = () => {
  const { isAuthenticated, isLoading } = useAuth();
  const [isReady, setIsReady] = useState(false);

  // Wait for navigation to be ready
  useEffect(() => {
    // The previous implementation wrapped this in a try/catch whose body
    // was only a comment — the catch was provably unreachable (nothing in
    // the try could throw). The finally just marked readiness, so the
    // try/finally is replaced with a direct state set.
    setIsReady(true);
  }, []);

  if (!isReady || isLoading) {
    return <LoadingScreen />;
  }

  return (
    <NavigationContainer linking={linking}>
      <Stack.Navigator
        initialRouteName={isAuthenticated ? 'Main' : 'Login'}
        screenOptions={{
          headerStyle: {
            backgroundColor: '#2196F3',
          },
          headerTintColor: '#fff',
          headerTitleStyle: {
            fontWeight: 'bold',
          },
          animation: 'slide_from_right',
          animationDuration: 250,
        }}
      >
        {!isAuthenticated ? (
          <>
            {/* Auth Flow Screens */}
            <Stack.Screen
              name="Login"
              component={LoginScreen}
              options={{
                title: 'Sign In',
                headerShown: false,
              }}
            />
            <Stack.Screen
              name="Register"
              component={RegisterScreen}
              options={{
                title: 'Create Account',
                headerBackTitle: 'Back',
              }}
            />
            <Stack.Screen
              name="ForgotPassword"
              component={ForgotPasswordScreen}
              options={{
                title: 'Reset Password',
                presentation: 'modal',
              }}
            />
            <Stack.Screen
              name="BiometricAuth"
              component={BiometricAuthScreen}
              options={{
                title: 'Biometric Authentication',
                headerShown: false,
                presentation: 'fullScreenModal',
              }}
            />
          </>
        ) : (
          <>
            {/* Main App */}
            <Stack.Screen
              name="Main"
              component={MainAppNavigator}
              options={{
                headerShown: false,
              }}
            />
          </>
        )}
      </Stack.Navigator>
    </NavigationContainer>
  );
};

const styles = StyleSheet.create({
  loadingContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    backgroundColor: '#fff',
  },
});

export default AuthNavigator;
